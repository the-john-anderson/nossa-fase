import { Component, signal } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { form, FormField, maxLength } from '@angular/forms/signals';

import { TextField, type TextFieldSize } from './text-field';

@Component({
  imports: [TextField],
  template: `
    <pm-text-field
      label="Nome no quadro"
      [strict]="strict()"
      [multiline]="multiline()"
      [maxLength]="max()"
      [size]="size()"
      [(value)]="text"
    />
  `,
})
class Host {
  readonly strict = signal(false);
  readonly multiline = signal(false);
  readonly max = signal<number | undefined>(undefined);
  readonly size = signal<TextFieldSize>('md');
  readonly text = signal('');
}

@Component({
  imports: [FormField, TextField],
  template: `<pm-text-field label="Apelido" strict [formField]="form.nickname" />`,
})
class FormHost {
  readonly form = form(signal({ nickname: '' }), (path) => {
    maxLength(path.nickname, 12);
  });
}

describe('TextField', () => {
  let fixture: ComponentFixture<Host>;
  let host: Host;
  let root: HTMLElement;

  function control(from = root): HTMLInputElement | HTMLTextAreaElement {
    const found = from.querySelector<HTMLInputElement | HTMLTextAreaElement>('input, textarea');
    if (!found) {
      throw new Error('Não achei o campo');
    }
    return found;
  }

  async function type(text: string): Promise<void> {
    control().value = text;
    control().dispatchEvent(new Event('input'));
    await fixture.whenStable();
  }

  const counter = (): string | undefined => root.querySelector('.counter')?.textContent;
  const announced = (): string | undefined =>
    root.querySelector('[aria-live="polite"]')?.textContent;

  beforeEach(() => {
    fixture = TestBed.createComponent(Host);
    host = fixture.componentInstance;
    root = fixture.nativeElement as HTMLElement;
  });

  it.each([false, true])(
    'com strict o navegador para de aceitar letras no limite (multiline: %s)',
    async (multiline) => {
      host.multiline.set(multiline);
      host.strict.set(true);
      host.max.set(60);
      await fixture.whenStable();
      expect(control().tagName).toBe(multiline ? 'TEXTAREA' : 'INPUT');
      expect(control().getAttribute('maxlength')).toBe('60');
      await type('João e Maria');
      expect([host.text(), counter()]).toEqual(['João e Maria', '12/60']);
    },
  );

  it('sem strict nada é cortado: o texto a mais fica e quem avisa é o contador', async () => {
    host.max.set(5);
    await fixture.whenStable();
    expect(control().hasAttribute('maxlength')).toBe(false);
    await type('Família');
    expect([host.text(), counter(), announced()]).toEqual([
      'Família',
      '7/5',
      'Passou 2 caracteres do limite.',
    ]);
  });

  it('sem limite não há o que travar nem contar', async () => {
    host.strict.set(true);
    await fixture.whenStable();
    expect(control().hasAttribute('maxlength')).toBe(false);
    expect([counter(), announced()]).toEqual([undefined, undefined]);
  });

  it('com strict o limite também pode vir do esquema do formulário', async () => {
    const formFixture = TestBed.createComponent(FormHost);
    await formFixture.whenStable();
    const field = control(formFixture.nativeElement as HTMLElement);
    expect(field.getAttribute('maxlength')).toBe('12');
  });

  it('conta como o servidor, um emoji é um caractere, e só fala quando está acabando', async () => {
    host.strict.set(true);
    host.max.set(25);
    await fixture.whenStable();
    await type('💍💍💍💍');
    expect([counter(), announced()]).toEqual(['4/25', '']);
    await type('💍💍💍💍💍');
    expect([counter(), announced()]).toEqual(['5/25', 'Restam 20 caracteres.']);
    await type('a'.repeat(25));
    expect([counter(), announced()]).toEqual(['25/25', 'Restam 0 caracteres.']);
  });

  it('o campo principal da tela é mais alto, e o tamanho normal é o padrão', async () => {
    await fixture.whenStable();
    const height = (): number => Number.parseFloat(getComputedStyle(control()).minHeight);
    const normal = height();
    host.size.set('lg');
    await fixture.whenStable();
    expect(height()).toBeGreaterThan(normal);

    const formFixture = TestBed.createComponent(FormHost);
    await formFixture.whenStable();
    const field = control(formFixture.nativeElement as HTMLElement);
    expect(Number.parseFloat(getComputedStyle(field).minHeight)).toBe(normal);
  });
});
