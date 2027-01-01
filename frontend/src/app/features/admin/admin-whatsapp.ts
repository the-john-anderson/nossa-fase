import { Component, computed, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import {
  type DispatchWhatsAppResult,
  type WhatsAppCampaignTemplate,
  type WhatsAppMessage,
  type WhatsAppMessageStatus,
  type WhatsAppProviderKind,
  type WhatsAppRecipientFilter,
  type WhatsAppTemplate,
  type WhatsAppTriggerType,
} from '../../core/api/models';
import { FullDatePipe } from '../../core/dates/dates';
import { PagedList } from '../../core/state/paged-list';
import { Button, Chip } from '../../shared';
import { maskPhone } from '../mochila/br-documents';
import { AdminProblem } from './admin-problem';

const TEMPLATE_OPTIONS: readonly {
  readonly id: WhatsAppCampaignTemplate;
  readonly label: string;
  readonly description: string;
}[] = [
  {
    id: 'convite_inicial',
    label: 'Convite inicial',
    description: 'Envia o convite oficial com link individual para /convite?c=...&m=...',
  },
  {
    id: 'lembrete_rodada',
    label: 'Lembrete da rodada ativa',
    description: 'Pede confirmação ou reconfirmação para a rodada ativa no momento.',
  },
  {
    id: 'vespera_qrcode',
    label: 'Véspera + QR Code',
    description: 'Avisa sobre a entrada com QR Code e envia o link direto (com imagem opcional).',
  },
];

const RECIPIENT_FILTERS: readonly {
  readonly id: WhatsAppRecipientFilter;
  readonly label: string;
}[] = [
  { id: 'all_invited', label: 'Todos os convidados elegíveis' },
  { id: 'pending_in_round', label: 'Pendentes / aguardando reconfirmação na rodada' },
  { id: 'confirmed', label: 'Apenas confirmados' },
];

const STATUS_FILTERS: readonly {
  readonly id: WhatsAppMessageStatus | null;
  readonly label: string;
}[] = [
  { id: null, label: 'Todos' },
  { id: 'sent', label: 'Enviadas' },
  { id: 'delivered', label: 'Entregues' },
  { id: 'read', label: 'Lidas' },
  { id: 'failed', label: 'Falhas' },
];

const TEMPLATE_LABELS: Readonly<Record<WhatsAppTemplate, string>> = {
  convite_inicial: 'Convite inicial',
  lembrete_rodada: 'Lembrete da rodada',
  vespera_qrcode: 'Véspera + QR Code',
  alerta_acompanhante_recusado: 'Alerta automático (acompanhante recusou)',
};

const TRIGGER_LABELS: Readonly<Record<WhatsAppTriggerType, string>> = {
  manual_campaign: 'Campanha manual',
  auto_companion_declined: 'Automático',
  eve_qr_code: 'Véspera (QR Code)',
};

const STATUS_LABELS: Readonly<Record<WhatsAppMessageStatus, string>> = {
  queued: 'Na fila',
  sent: 'Enviada',
  delivered: 'Entregue',
  read: 'Lida',
  failed: 'Falhou',
};

@Component({
  selector: 'app-admin-whatsapp',
  imports: [AdminProblem, Button, Chip, FullDatePipe],
  templateUrl: './admin-whatsapp.html',
  styleUrl: './admin-whatsapp.css',
})
export class AdminWhatsApp {
  private readonly api = inject(ApiClient);

  protected readonly templateOptions = TEMPLATE_OPTIONS;
  protected readonly recipientFilters = RECIPIENT_FILTERS;
  protected readonly statusFilters = STATUS_FILTERS;
  protected readonly templateLabels = TEMPLATE_LABELS;
  protected readonly triggerLabels = TRIGGER_LABELS;
  protected readonly statusLabels = STATUS_LABELS;
  protected readonly formatPhone = maskPhone;

  protected readonly selectedTemplate = signal<WhatsAppCampaignTemplate>('convite_inicial');
  protected readonly selectedRecipientFilter = signal<WhatsAppRecipientFilter>('all_invited');
  protected readonly includeQrHeader = signal(false);
  protected readonly statusFilter = signal<WhatsAppMessageStatus | null>(null);
  protected readonly provider = signal<WhatsAppProviderKind>('mock');

  protected readonly dispatching = signal(false);
  protected readonly dispatchError = signal<ApiError | null>(null);
  protected readonly lastResult = signal<DispatchWhatsAppResult | null>(null);

  protected readonly isEveTemplate = computed(() => this.selectedTemplate() === 'vespera_qrcode');

  protected readonly messages = new PagedList<WhatsAppMessage>(async (before) => {
    const page = await this.api.getAdminWhatsAppMessages({
      before,
      limit: 25,
      status: this.statusFilter(),
    });
    this.provider.set(page.provider);
    return { items: page.messages, next: page.next_before };
  });

  constructor() {
    void this.messages.refresh();
  }

  protected onTemplateChange(event: Event): void {
    const next = (event.target as HTMLSelectElement).value as WhatsAppCampaignTemplate;
    this.selectedTemplate.set(next);
    if (next === 'vespera_qrcode') {
      this.selectedRecipientFilter.set('confirmed');
    } else if (next === 'lembrete_rodada') {
      this.selectedRecipientFilter.set('pending_in_round');
    } else {
      this.selectedRecipientFilter.set('all_invited');
      this.includeQrHeader.set(false);
    }
  }

  protected onRecipientFilterChange(event: Event): void {
    this.selectedRecipientFilter.set(
      (event.target as HTMLSelectElement).value as WhatsAppRecipientFilter,
    );
  }

  protected onIncludeQrChange(event: Event): void {
    this.includeQrHeader.set((event.target as HTMLInputElement).checked);
  }

  protected setStatusFilter(status: WhatsAppMessageStatus | null): void {
    this.statusFilter.set(status);
    void this.messages.refresh();
  }

  protected async dispatch(event: Event): Promise<void> {
    event.preventDefault();
    await this.runDispatch();
  }

  protected async runDispatch(): Promise<void> {
    if (this.dispatching()) {
      return;
    }
    this.dispatching.set(true);
    this.dispatchError.set(null);
    try {
      const result = await this.api.dispatchAdminWhatsApp({
        template_name: this.selectedTemplate(),
        recipient_filter: this.selectedRecipientFilter(),
        include_qr_image_header: this.isEveTemplate() && this.includeQrHeader(),
      });
      this.lastResult.set(result);
      await this.messages.refresh();
    } catch (cause) {
      this.dispatchError.set(toApiError(cause));
    } finally {
      this.dispatching.set(false);
    }
  }
}
