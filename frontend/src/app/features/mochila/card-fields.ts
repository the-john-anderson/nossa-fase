import { Component, computed, input } from '@angular/core';
import { type FieldTree, FormField } from '@angular/forms/signals';

import { cardBrand, cvvLengths, maskCardNumber, maskCvv, maskExpiry } from './br-documents';
import { CardBrandBadge } from './card-brand-badge';
import { type CardModel } from './checkout-form';
import { InputMask } from './input-mask';
import { type InstallmentOption } from './installments';
import { InstallmentsField } from './installments-field';
import { PaymentField } from './payment-field';

/** Os campos de um cartão e as parcelas dele. O que vier dentro da tag aparece antes do número. */
@Component({
  selector: 'app-card-fields',
  imports: [CardBrandBadge, FormField, InputMask, InstallmentsField, PaymentField],
  template: `
    <fieldset>
      <legend>{{ legend() }}</legend>
      <div class="stack">
        <ng-content />
        <app-payment-field
          label="Número do cartão"
          inputMode="numeric"
          data-testid="card-number"
          [autocomplete]="autofill('cc-number')"
          [pmInputMask]="maskCardNumber"
          [formField]="card().number"
        >
          <app-card-brand-badge fieldSuffix [brand]="brand()" />
        </app-payment-field>
        <app-payment-field
          label="Nome impresso no cartão"
          data-testid="card-holder"
          [autocomplete]="autofill('cc-name')"
          [formField]="card().holder_name"
        />
        <div class="pair even">
          <app-payment-field
            label="Validade"
            hint="Formato: MM/AA"
            inputMode="numeric"
            data-testid="card-expiry"
            [autocomplete]="autofill('cc-exp')"
            [pmInputMask]="maskExpiry"
            [formField]="card().expiry"
          />
          <app-payment-field
            label="Código CVV"
            inputMode="numeric"
            data-testid="card-cvv"
            [autocomplete]="autofill('cc-csc')"
            [hint]="cvvHint()"
            [pmInputMask]="maskCvv"
            [formField]="card().cvv"
          />
        </div>
        <app-installments-field
          [controlId]="section() ? section() + '-parcelas' : 'parcelas'"
          [choices]="choices()"
          [formField]="card().installments"
        />
      </div>
    </fieldset>
  `,
  styleUrl: './payment-group.css',
})
export class CardFields {
  readonly card = input.required<FieldTree<CardModel>>();
  readonly legend = input.required<string>();
  readonly choices = input.required<readonly InstallmentOption[]>();
  /** Como `section-cartao1`: o preenchimento automático não mistura um cartão com o outro. */
  readonly section = input('');

  protected readonly brand = computed(() => cardBrand(this.card().number().value()));
  protected readonly cvvHint = computed(() => {
    const lengths = cvvLengths(this.brand());
    const side = lengths.length > 1 ? '' : lengths[0] === 4 ? ', na frente' : ', no verso';
    return `${lengths.join(' ou ')} dígitos${side}`;
  });

  protected readonly maskCardNumber = maskCardNumber;
  protected readonly maskExpiry = maskExpiry;
  protected readonly maskCvv = (text: string): string => maskCvv(text, this.brand());

  protected autofill(token: string): string {
    return `${this.section()} ${token}`.trim();
  }
}
