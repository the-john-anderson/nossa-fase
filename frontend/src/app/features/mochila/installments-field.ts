import {
  booleanAttribute,
  Component,
  computed,
  type ElementRef,
  input,
  model,
  output,
  viewChild,
} from '@angular/core';
import { type FormValueControl, type ValidationError } from '@angular/forms/signals';

import { type InstallmentOption } from './installments';

/** Lista de parcelas de um cartão, com Signal Forms. Mostra a maior opção se a escolhida não couber. */
@Component({
  selector: 'app-installments-field',
  template: `
    <label [attr.for]="controlId()">Parcelas</label>
    <select
      #control
      [id]="controlId()"
      [name]="name()"
      [value]="'' + shown()"
      [attr.aria-invalid]="message() !== null"
      [attr.aria-describedby]="describedBy()"
      (change)="choose($event)"
      (blur)="touch.emit()"
    >
      @for (choice of choices(); track choice.count) {
        <option [value]="'' + choice.count" [selected]="choice.count === shown()">
          {{ choice.label }}
        </option>
      }
    </select>
    <p class="note" [id]="controlId() + '-dica'">
      @if (uneven() && unevenNote()) {
        {{ unevenNote() }}
      }
    </p>
    @if (message(); as text) {
      <p class="error" [id]="controlId() + '-erro'">{{ text }}</p>
    }
  `,
  styleUrl: './installments-field.css',
})
export class InstallmentsField implements FormValueControl<number> {
  readonly value = model(1);
  readonly choices = input.required<readonly InstallmentOption[]>();
  readonly controlId = input('parcelas');
  readonly unevenNote = input('A diferença de centavos da divisão entra em uma das parcelas.');

  readonly name = input('');
  readonly touched = input(false, { transform: booleanAttribute });
  readonly errors = input<readonly ValidationError.WithOptionalFieldTree[]>([]);
  readonly touch = output();

  private readonly control = viewChild.required<ElementRef<HTMLSelectElement>>('control');
  private readonly selected = computed(() => {
    const list = this.choices();
    const current = this.value();
    const first = list[0];
    return (
      list.find(({ count }) => count === current) ??
      (first && current < first.count ? first : list.at(-1))
    );
  });
  protected readonly shown = computed(() => this.selected()?.count ?? this.value());
  protected readonly uneven = computed(() => this.selected()?.uneven === true);
  protected readonly message = computed(() =>
    this.touched() ? (this.errors().find((error) => error.message)?.message ?? null) : null,
  );
  protected readonly describedBy = computed(() => {
    const hint = `${this.controlId()}-dica`;
    return this.message() === null ? hint : `${this.controlId()}-erro ${hint}`;
  });

  focus(options?: FocusOptions): void {
    this.control().nativeElement.focus(options);
  }

  protected choose(event: Event): void {
    if (event.target instanceof HTMLSelectElement) {
      this.value.set(Number(event.target.value));
    }
  }
}
