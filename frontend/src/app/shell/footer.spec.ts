import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';

import { Footer } from './footer';

describe('Footer', () => {
  it('leva às páginas legais', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(Footer);
    fixture.detectChanges();
    const footer = (fixture.nativeElement as HTMLElement).querySelector(
      'footer[data-testid="site-footer"]',
    );
    const links = Array.from(footer?.querySelectorAll('nav a') ?? []);
    expect(links.map((link) => [link.textContent, link.getAttribute('href')])).toEqual([
      ['Política de Privacidade', '/privacidade'],
      ['Termos de Uso', '/termos'],
    ]);
    const invite = footer?.querySelector<HTMLAnchorElement>('[data-testid="footer-invite"]');
    expect([invite?.textContent.trim(), invite?.getAttribute('href')]).toEqual([
      'Confirmar presença',
      '/convite',
    ]);
  });

  it('declara amor ao código aberto e leva ao repositório do site', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(Footer);
    fixture.detectChanges();
    const badge = (fixture.nativeElement as HTMLElement).querySelector('a.open-source');
    expect(badge?.getAttribute('href')).toBe('https://github.com/the-john-anderson/nossa-fase');
    expect(badge?.textContent.replace(/\s+/g, ' ').trim()).toBe(
      'Eu amo código aberto: veja o deste site no GitHub',
    );
  });

  it('convida para o Quadro dos Apoiadores, menos dentro da área do próprio quadro', () => {
    TestBed.configureTestingModule({ providers: [provideRouter([])] });
    const fixture = TestBed.createComponent(Footer);
    const root = fixture.nativeElement as HTMLElement;
    const links = (): (string | null)[] =>
      Array.from(root.querySelectorAll('a'), (link) => link.getAttribute('href'));
    fixture.detectChanges();
    const invite = root.querySelector('a[href="/quadro"]');
    expect(invite?.textContent).toBe('Quadro dos Apoiadores');

    fixture.componentRef.setInput('lean', true);
    fixture.detectChanges();
    expect(links()).toEqual(['/privacidade', '/termos']);
    expect(root.querySelector('.couple')?.textContent).toContain('John & Laila');
  });
});
