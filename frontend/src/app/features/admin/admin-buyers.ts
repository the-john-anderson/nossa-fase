import { Component, computed, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import { type Buyer, type BuyerStatusFilter, type OrderStatus } from '../../core/api/models';
import { FullDatePipe } from '../../core/dates/dates';
import { PagedList } from '../../core/state/paged-list';
import { Button, Chip, Dialog, Icon } from '../../shared';
import { digitsOf, isValidPhone, maskPhone } from '../mochila/br-documents';
import { AdminProblem } from './admin-problem';

const ORDER_STATUS_LABELS: Readonly<Record<OrderStatus, string>> = {
  pending: 'aguardando',
  paid: 'pago',
  declined: 'recusado',
  expired: 'expirado',
  refunded: 'estornado',
};

const FILTERS: readonly { readonly id: BuyerStatusFilter | null; readonly label: string }[] = [
  { id: null, label: 'Todos' },
  { id: 'paid', label: 'Pago' },
  { id: 'unpaid', label: 'Não concluiu' },
];

@Component({
  selector: 'app-admin-buyers',
  imports: [AdminProblem, Button, Chip, Dialog, FullDatePipe, Icon],
  templateUrl: './admin-buyers.html',
  styleUrl: './admin-buyers.css',
})
export class AdminBuyers {
  private readonly api = inject(ApiClient);

  protected readonly filters = FILTERS;
  protected readonly searchInput = signal('');
  protected readonly activeQuery = signal('');
  protected readonly statusFilter = signal<BuyerStatusFilter | null>(null);
  protected readonly announcement = signal('');
  protected readonly orderStatusLabels = ORDER_STATUS_LABELS;
  protected readonly formatPhone = maskPhone;

  protected readonly buyers = new PagedList<Buyer>(async (before) => {
    const page = await this.api.getAdminBuyers({
      before,
      limit: 25,
      q: this.activeQuery() || null,
      status: this.statusFilter(),
    });
    return { items: page.buyers, next: page.next_before };
  });

  protected readonly editing = signal<Buyer | null>(null);
  protected readonly editOpen = signal(false);
  protected readonly editName = signal('');
  protected readonly editPhone = signal('');
  protected readonly editError = signal<string | null>(null);
  protected readonly saving = signal(false);

  protected readonly deleting = signal<Buyer | null>(null);
  protected readonly deleteOpen = signal(false);
  protected readonly deleteBusy = signal(false);
  protected readonly promotingKey = signal<string | null>(null);
  protected readonly actionError = signal<ApiError | null>(null);

  protected readonly hasActiveFilters = computed(
    () => this.activeQuery() !== '' || this.statusFilter() !== null,
  );

  constructor() {
    void this.buyers.refresh();
  }

  protected onSearchInput(event: Event): void {
    this.searchInput.set((event.target as HTMLInputElement).value);
  }

  protected applySearch(event: Event): void {
    event.preventDefault();
    this.activeQuery.set(this.searchInput().trim());
    void this.buyers.refresh();
  }

  protected clearSearch(): void {
    this.searchInput.set('');
    this.activeQuery.set('');
    this.statusFilter.set(null);
    void this.buyers.refresh();
  }

  protected setStatusFilter(status: BuyerStatusFilter | null): void {
    this.statusFilter.set(status);
    void this.buyers.refresh();
  }

  protected whatsappHref(phone: string): string {
    return `https://wa.me/55${digitsOf(phone)}`;
  }

  protected openEdit(buyer: Buyer): void {
    this.editing.set(buyer);
    this.editName.set(buyer.full_name);
    this.editPhone.set(maskPhone(buyer.phone));
    this.editError.set(null);
    this.actionError.set(null);
    this.editOpen.set(true);
  }

  protected onEditNameInput(event: Event): void {
    this.editName.set((event.target as HTMLInputElement).value);
    this.editError.set(null);
  }

  protected onEditPhoneInput(event: Event): void {
    const input = event.target as HTMLInputElement;
    const masked = maskPhone(input.value);
    input.value = masked;
    this.editPhone.set(masked);
    this.editError.set(null);
  }

  protected async saveEdit(event: Event): Promise<void> {
    event.preventDefault();
    const target = this.editing();
    if (!target || this.saving()) {
      return;
    }
    const name = this.editName().trim();
    const phone = digitsOf(this.editPhone());
    if (name.length === 0 || name.length > 100) {
      this.editError.set('Informe o nome completo (até 100 caracteres).');
      return;
    }
    if (!isValidPhone(phone)) {
      this.editError.set('Telefone inválido. Informe DDD e número, como (11) 99999-9999.');
      return;
    }
    this.saving.set(true);
    this.editError.set(null);
    try {
      const updated = await this.api.updateAdminBuyer(target.id, { full_name: name, phone });
      this.buyers.update(target.id, () => updated);
      this.editOpen.set(false);
      this.announcement.set(`Contato de ${updated.full_name} atualizado.`);
    } catch (cause) {
      this.editError.set(toApiError(cause).message);
    } finally {
      this.saving.set(false);
    }
  }

  protected async promote(buyer: Buyer, listStatus: 'invited' | 'waitlist'): Promise<void> {
    if (this.promotingKey() !== null || buyer.linked_family_id !== null) {
      return;
    }
    const key = `${buyer.id}:${listStatus}`;
    this.promotingKey.set(key);
    this.actionError.set(null);
    try {
      const result = await this.api.promoteAdminBuyer(buyer.id, {
        list_status: listStatus,
        priority: 2,
        group_name: 'Geral',
        max_slots: 2,
      });
      this.buyers.update(buyer.id, (current) => ({
        ...current,
        linked_family_id: result.linked_family_id,
      }));
      this.announcement.set(
        listStatus === 'invited'
          ? `${buyer.full_name} adicionado à lista de convidados.`
          : `${buyer.full_name} adicionado à lista de espera.`,
      );
    } catch (cause) {
      this.actionError.set(toApiError(cause));
    } finally {
      this.promotingKey.set(null);
    }
  }

  protected askDelete(buyer: Buyer): void {
    this.deleting.set(buyer);
    this.actionError.set(null);
    this.deleteOpen.set(true);
  }

  protected async confirmDelete(): Promise<void> {
    const target = this.deleting();
    if (!target || this.deleteBusy()) {
      return;
    }
    this.deleteBusy.set(true);
    this.actionError.set(null);
    try {
      await this.api.deleteAdminBuyer(target.id);
      this.deleteOpen.set(false);
      this.announcement.set(`Cadastro de ${target.full_name} removido.`);
      await this.buyers.refresh();
    } catch (cause) {
      this.deleteOpen.set(false);
      this.actionError.set(toApiError(cause));
    } finally {
      this.deleteBusy.set(false);
    }
  }
}
