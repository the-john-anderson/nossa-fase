import { Component, computed, DOCUMENT, inject, signal } from '@angular/core';

import { ApiClient } from '../../core/api/api-client';
import { type ApiError, toApiError } from '../../core/api/api-error';
import {
  type AdminGuestFamily,
  type AdminGuestMember,
  type AgeBracket,
  type EventSettings,
  type GuestListStatus,
  type GuestSummary,
  type ImportCommitResult,
  type ImportPreview,
  type RsvpRound,
  type RsvpStatus,
} from '../../core/api/models';
import { Button, Chip, Dialog, Icon } from '../../shared';
import { digitsOf, isValidPhone, maskPhone } from '../mochila/br-documents';
import { AdminProblem } from './admin-problem';

type GuestsSubView = 'list' | 'settings' | 'spreadsheet';

const SUB_VIEWS: readonly { readonly id: GuestsSubView; readonly label: string }[] = [
  { id: 'list', label: 'Lista & Espera' },
  { id: 'settings', label: 'Rodadas & Regras' },
  { id: 'spreadsheet', label: 'Planilha (.xlsx / .csv)' },
];

const LIST_STATUS_FILTERS: readonly {
  readonly id: GuestListStatus | null;
  readonly label: string;
}[] = [
  { id: 'invited', label: 'Convidados' },
  { id: 'waitlist', label: 'Lista de espera' },
  { id: 'archived', label: 'Arquivados' },
  { id: null, label: 'Todas' },
];

const PRIORITY_OPTIONS = [1, 2, 3, 4] as const;

const RSVP_LABELS: Readonly<Record<RsvpStatus, string>> = {
  pending: 'Pendente',
  confirmed: 'Confirmado',
  declined: 'Recusado',
};

const AGE_LABELS: Readonly<Record<AgeBracket, string>> = {
  adult: 'Adulto',
  child: 'Criança',
  baby: 'Bebê',
};

const LIST_STATUS_LABELS: Readonly<Record<GuestListStatus, string>> = {
  invited: 'Convidado',
  waitlist: 'Espera',
  archived: 'Arquivado',
};

@Component({
  selector: 'app-admin-guests',
  imports: [AdminProblem, Button, Chip, Dialog, Icon],
  templateUrl: './admin-guests.html',
  styleUrl: './admin-guests.css',
})
export class AdminGuests {
  private readonly api = inject(ApiClient);
  private readonly document = inject(DOCUMENT);

  protected readonly subViews = SUB_VIEWS;
  protected readonly listStatusFilters = LIST_STATUS_FILTERS;
  protected readonly priorities = PRIORITY_OPTIONS;
  protected readonly rsvpLabels = RSVP_LABELS;
  protected readonly ageLabels = AGE_LABELS;
  protected readonly listStatusLabels = LIST_STATUS_LABELS;
  protected readonly formatPhone = maskPhone;

  protected readonly subView = signal<GuestsSubView>('list');
  protected readonly loading = signal(true);
  protected readonly refreshing = signal(false);
  protected readonly error = signal<ApiError | null>(null);
  protected readonly actionError = signal<ApiError | null>(null);
  protected readonly announcement = signal('');

  protected readonly summary = signal<GuestSummary | null>(null);
  protected readonly families = signal<readonly AdminGuestFamily[]>([]);
  protected readonly rounds = signal<readonly RsvpRound[]>([]);
  protected readonly activeRound = signal<RsvpRound | null>(null);
  protected readonly settings = signal<EventSettings | null>(null);

  // Filtros da lista
  protected readonly listStatusFilter = signal<GuestListStatus | null>('invited');
  protected readonly priorityFilter = signal<number | null>(null);
  protected readonly rsvpFilter = signal<RsvpStatus | null>(null);
  protected readonly reconfirmOnly = signal(false);
  protected readonly searchInput = signal('');
  protected readonly activeQuery = signal('');

  // Diálogo de família (criar / editar)
  protected readonly familyDialogOpen = signal(false);
  protected readonly editingFamily = signal<AdminGuestFamily | null>(null);
  protected readonly famLabel = signal('');
  protected readonly famGroup = signal('Geral');
  protected readonly famPriority = signal(2);
  protected readonly famListStatus = signal<GuestListStatus>('invited');
  protected readonly famMaxSlots = signal(2);
  protected readonly famNotes = signal('');
  protected readonly famHeadName = signal('');
  protected readonly famHeadPhone = signal('');
  protected readonly familyFormError = signal<string | null>(null);
  protected readonly savingFamily = signal(false);

  // Diálogo de membro (adicionar / editar)
  protected readonly memberDialogOpen = signal(false);
  protected readonly memberTargetFamily = signal<AdminGuestFamily | null>(null);
  protected readonly editingMember = signal<AdminGuestMember | null>(null);
  protected readonly memName = signal('');
  protected readonly memPhone = signal('');
  protected readonly memAge = signal<AgeBracket>('adult');
  protected readonly memIsHead = signal(false);
  protected readonly memRsvp = signal<RsvpStatus>('pending');
  protected readonly memDietary = signal('');
  protected readonly memOptOut = signal(false);
  protected readonly memberFormError = signal<string | null>(null);
  protected readonly savingMember = signal(false);

  // Confirmação de exclusão
  protected readonly deleteTarget = signal<
    | { readonly kind: 'family'; readonly family: AdminGuestFamily }
    | { readonly kind: 'member'; readonly member: AdminGuestMember }
    | null
  >(null);
  protected readonly deleteOpen = signal(false);
  protected readonly deleteBusy = signal(false);

  // Promoção em andamento
  protected readonly promotingFamilyId = signal<string | null>(null);

  // Rodadas e configurações
  protected readonly newRoundName = signal('');
  protected readonly newRoundActivate = signal(true);
  protected readonly savingRound = signal(false);
  protected readonly roundError = signal<string | null>(null);
  protected readonly activatingRoundId = signal<string | null>(null);

  protected readonly setCapacity = signal('150');
  protected readonly setWeightAdult = signal('1.00');
  protected readonly setWeightChild = signal('0.50');
  protected readonly setWeightBaby = signal('0.00');
  protected readonly setLabelAdult = signal('Adulto (11+ anos)');
  protected readonly setLabelChild = signal('Criança (6 a 10 anos)');
  protected readonly setLabelBaby = signal('Bebê (0 a 5 anos)');
  protected readonly savingSettings = signal(false);
  protected readonly settingsError = signal<string | null>(null);

  // Planilha (.xlsx / .csv)
  protected readonly selectedFile = signal<File | null>(null);
  protected readonly importPreview = signal<ImportPreview | null>(null);
  protected readonly importResult = signal<ImportCommitResult | null>(null);
  protected readonly importError = signal<string | null>(null);
  protected readonly importBusy = signal(false);
  protected readonly exportStatus = signal<GuestListStatus | null>(null);
  protected readonly exportGroup = signal('');

  protected readonly hasActiveFilters = computed(
    () =>
      this.activeQuery() !== '' ||
      this.priorityFilter() !== null ||
      this.rsvpFilter() !== null ||
      this.reconfirmOnly(),
  );

  constructor() {
    void this.loadAll();
  }

  protected async loadAll(): Promise<void> {
    const isInitial = this.summary() === null;
    if (isInitial) {
      this.loading.set(true);
    } else {
      this.refreshing.set(true);
    }
    this.error.set(null);
    try {
      const [summary, list, rounds] = await Promise.all([
        this.api.getAdminGuestsSummary(),
        this.api.getAdminGuestFamilies(this.currentFilterQuery()),
        this.api.getAdminRsvpRounds(),
      ]);
      this.summary.set(summary);
      this.families.set(list.families);
      this.activeRound.set(list.active_round);
      this.rounds.set(rounds.rounds);
      this.syncSettingsForm(list.settings);
    } catch (cause) {
      this.error.set(toApiError(cause));
    } finally {
      this.loading.set(false);
      this.refreshing.set(false);
    }
  }

  protected async refreshList(): Promise<void> {
    this.refreshing.set(true);
    this.actionError.set(null);
    try {
      const [summary, list] = await Promise.all([
        this.api.getAdminGuestsSummary(),
        this.api.getAdminGuestFamilies(this.currentFilterQuery()),
      ]);
      this.summary.set(summary);
      this.families.set(list.families);
      this.activeRound.set(list.active_round);
    } catch (cause) {
      this.actionError.set(toApiError(cause));
    } finally {
      this.refreshing.set(false);
    }
  }

  protected setListStatusFilter(status: GuestListStatus | null): void {
    this.listStatusFilter.set(status);
    void this.refreshList();
  }

  protected setPriorityFilter(priority: number | null): void {
    this.priorityFilter.set(this.priorityFilter() === priority ? null : priority);
    void this.refreshList();
  }

  protected toggleReconfirmOnly(): void {
    this.reconfirmOnly.update((value) => !value);
    void this.refreshList();
  }

  protected onSearchInput(event: Event): void {
    this.searchInput.set((event.target as HTMLInputElement).value);
  }

  protected applySearch(event: Event): void {
    event.preventDefault();
    this.activeQuery.set(this.searchInput().trim());
    void this.refreshList();
  }

  protected clearFilters(): void {
    this.searchInput.set('');
    this.activeQuery.set('');
    this.priorityFilter.set(null);
    this.rsvpFilter.set(null);
    this.reconfirmOnly.set(false);
    void this.refreshList();
  }

  protected inviteUrl(family: AdminGuestFamily, member: AdminGuestMember): string {
    const origin = this.document.defaultView?.location.origin ?? 'https://nossafase.live';
    return `${origin}/convite?c=${encodeURIComponent(family.invite_code)}&m=${encodeURIComponent(member.id)}`;
  }

  protected whatsappInviteHref(family: AdminGuestFamily, member: AdminGuestMember): string | null {
    if (!member.phone) {
      return null;
    }
    const url = this.inviteUrl(family, member);
    const text = `Olá ${member.full_name}! Aqui está o convite do casamento de John & Laila para confirmar sua presença e ver os detalhes da festa: ${url}`;
    return `https://wa.me/55${digitsOf(member.phone)}?text=${encodeURIComponent(text)}`;
  }

  protected async copyInviteLink(
    family: AdminGuestFamily,
    member: AdminGuestMember,
  ): Promise<void> {
    const url = this.inviteUrl(family, member);
    const clipboard = this.document.defaultView?.navigator.clipboard;
    if (!clipboard) {
      return;
    }
    try {
      await clipboard.writeText(url);
      this.announcement.set(`Link do convite de ${member.full_name} copiado.`);
    } catch {
      this.announcement.set('Não foi possível copiar o link automaticamente.');
    }
  }

  protected needsReconfirmation(member: AdminGuestMember): boolean {
    const activeId = this.activeRound()?.id;
    return (
      member.rsvp_status === 'confirmed' &&
      activeId !== undefined &&
      member.last_confirmed_round_id !== activeId
    );
  }

  protected openCreateFamily(): void {
    this.editingFamily.set(null);
    this.famLabel.set('');
    this.famGroup.set('Geral');
    this.famPriority.set(2);
    this.famListStatus.set(this.listStatusFilter() ?? 'invited');
    this.famMaxSlots.set(2);
    this.famNotes.set('');
    this.famHeadName.set('');
    this.famHeadPhone.set('');
    this.familyFormError.set(null);
    this.familyDialogOpen.set(true);
  }

  protected openEditFamily(family: AdminGuestFamily): void {
    this.editingFamily.set(family);
    this.famLabel.set(family.label);
    this.famGroup.set(family.group_name);
    this.famPriority.set(family.priority);
    this.famListStatus.set(family.list_status);
    this.famMaxSlots.set(family.max_slots);
    this.famNotes.set(family.internal_notes ?? '');
    this.familyFormError.set(null);
    this.familyDialogOpen.set(true);
  }

  protected onFamHeadPhoneInput(event: Event): void {
    const input = event.target as HTMLInputElement;
    const masked = maskPhone(input.value);
    input.value = masked;
    this.famHeadPhone.set(masked);
  }

  protected async saveFamily(event: Event): Promise<void> {
    event.preventDefault();
    if (this.savingFamily()) {
      return;
    }
    const label = this.famLabel().trim();
    const group = this.famGroup().trim() || 'Geral';
    const maxSlots = this.famMaxSlots();
    const priority = this.famPriority();
    const notes = this.famNotes().trim() || null;

    if (!label) {
      this.familyFormError.set('Informe o nome da família ou convite.');
      return;
    }
    if (!Number.isInteger(maxSlots) || maxSlots < 1 || maxSlots > 30) {
      this.familyFormError.set('Informe de 1 a 30 vagas.');
      return;
    }

    const editing = this.editingFamily();
    this.savingFamily.set(true);
    this.familyFormError.set(null);
    try {
      if (editing) {
        const updated = await this.api.updateAdminGuestFamily(editing.id, {
          label,
          list_status: this.famListStatus(),
          priority,
          group_name: group,
          max_slots: maxSlots,
          internal_notes: notes,
        });
        this.announcement.set(`Família ${updated.label} atualizada.`);
      } else {
        const headName = this.famHeadName().trim();
        const headPhone = digitsOf(this.famHeadPhone());
        const members = [];
        if (headName) {
          if (!isValidPhone(headPhone)) {
            this.familyFormError.set('Informe um WhatsApp com DDD válido para o responsável.');
            this.savingFamily.set(false);
            return;
          }
          members.push({
            full_name: headName,
            phone: headPhone,
            age_bracket: 'adult' as const,
            is_head: true,
          });
        }
        const created = await this.api.createAdminGuestFamily({
          label,
          list_status: this.famListStatus(),
          priority,
          group_name: group,
          max_slots: maxSlots,
          internal_notes: notes,
          members,
        });
        this.announcement.set(`Família ${created.label} criada.`);
      }
      this.familyDialogOpen.set(false);
      await this.refreshList();
    } catch (cause) {
      this.familyFormError.set(toApiError(cause).message);
    } finally {
      this.savingFamily.set(false);
    }
  }

  protected async promoteFamily(family: AdminGuestFamily): Promise<void> {
    if (this.promotingFamilyId() !== null) {
      return;
    }
    this.promotingFamilyId.set(family.id);
    this.actionError.set(null);
    try {
      await this.api.promoteAdminGuestFamily(family.id);
      this.announcement.set(`${family.label} promovida para a lista de convidados.`);
      await this.refreshList();
    } catch (cause) {
      this.actionError.set(toApiError(cause));
    } finally {
      this.promotingFamilyId.set(null);
    }
  }

  protected openAddMember(family: AdminGuestFamily): void {
    this.memberTargetFamily.set(family);
    this.editingMember.set(null);
    this.memName.set('');
    this.memPhone.set('');
    this.memAge.set('adult');
    this.memIsHead.set(family.members.every((member) => !member.is_head));
    this.memRsvp.set('pending');
    this.memDietary.set('');
    this.memOptOut.set(false);
    this.memberFormError.set(null);
    this.memberDialogOpen.set(true);
  }

  protected openEditMember(family: AdminGuestFamily, member: AdminGuestMember): void {
    this.memberTargetFamily.set(family);
    this.editingMember.set(member);
    this.memName.set(member.full_name);
    this.memPhone.set(member.phone ? maskPhone(member.phone) : '');
    this.memAge.set(member.age_bracket);
    this.memIsHead.set(member.is_head);
    this.memRsvp.set(member.rsvp_status);
    this.memDietary.set(member.dietary_restrictions ?? '');
    this.memOptOut.set(member.whatsapp_opt_out);
    this.memberFormError.set(null);
    this.memberDialogOpen.set(true);
  }

  protected onMemPhoneInput(event: Event): void {
    const input = event.target as HTMLInputElement;
    const masked = maskPhone(input.value);
    input.value = masked;
    this.memPhone.set(masked);
  }

  protected async saveMember(event: Event): Promise<void> {
    event.preventDefault();
    if (this.savingMember()) {
      return;
    }
    const name = this.memName().trim();
    const age = this.memAge();
    const phoneDigits = digitsOf(this.memPhone());
    const dietary = this.memDietary().trim() || null;

    if (!name) {
      this.memberFormError.set('Informe o nome completo do convidado.');
      return;
    }
    if (age === 'adult' && !isValidPhone(phoneDigits)) {
      this.memberFormError.set('Adultos precisam de telefone / WhatsApp com DDD.');
      return;
    }
    if (phoneDigits.length > 0 && !isValidPhone(phoneDigits)) {
      this.memberFormError.set('Telefone inválido. Informe DDD e número.');
      return;
    }

    const editing = this.editingMember();
    const family = this.memberTargetFamily();
    this.savingMember.set(true);
    this.memberFormError.set(null);
    try {
      if (editing) {
        await this.api.updateAdminGuestMember(editing.id, {
          full_name: name,
          phone: phoneDigits || null,
          age_bracket: age,
          is_head: this.memIsHead(),
          rsvp_status: this.memRsvp(),
          dietary_restrictions: dietary,
          whatsapp_opt_out: this.memOptOut(),
        });
        this.announcement.set(`Convidado ${name} atualizado.`);
      } else if (family) {
        await this.api.addAdminGuestMember(family.id, {
          full_name: name,
          phone: phoneDigits || null,
          age_bracket: age,
          is_head: this.memIsHead(),
          dietary_restrictions: dietary,
        });
        this.announcement.set(`${name} adicionado à família ${family.label}.`);
      }
      this.memberDialogOpen.set(false);
      await this.refreshList();
    } catch (cause) {
      this.memberFormError.set(toApiError(cause).message);
    } finally {
      this.savingMember.set(false);
    }
  }

  protected askDeleteFamily(family: AdminGuestFamily): void {
    this.deleteTarget.set({ kind: 'family', family });
    this.deleteOpen.set(true);
  }

  protected askDeleteMember(member: AdminGuestMember): void {
    this.deleteTarget.set({ kind: 'member', member });
    this.deleteOpen.set(true);
  }

  protected async confirmDelete(): Promise<void> {
    const target = this.deleteTarget();
    if (!target || this.deleteBusy()) {
      return;
    }
    this.deleteBusy.set(true);
    this.actionError.set(null);
    try {
      if (target.kind === 'family') {
        await this.api.deleteAdminGuestFamily(target.family.id);
        this.announcement.set(`Família ${target.family.label} removida.`);
      } else {
        await this.api.deleteAdminGuestMember(target.member.id);
        this.announcement.set(`${target.member.full_name} removido da lista.`);
      }
      this.deleteOpen.set(false);
      await this.refreshList();
    } catch (cause) {
      this.deleteOpen.set(false);
      this.actionError.set(toApiError(cause));
    } finally {
      this.deleteBusy.set(false);
    }
  }

  protected async createRound(event: Event): Promise<void> {
    event.preventDefault();
    const name = this.newRoundName().trim();
    if (!name || this.savingRound()) {
      this.roundError.set('Informe o nome da rodada (ex.: Rodada 2).');
      return;
    }
    this.savingRound.set(true);
    this.roundError.set(null);
    try {
      const created = await this.api.createAdminRsvpRound({
        name,
        activate: this.newRoundActivate(),
      });
      this.newRoundName.set('');
      this.announcement.set(`Rodada "${created.name}" criada.`);
      await this.loadAll();
    } catch (cause) {
      this.roundError.set(toApiError(cause).message);
    } finally {
      this.savingRound.set(false);
    }
  }

  protected async activateRound(round: RsvpRound): Promise<void> {
    if (this.activatingRoundId() !== null) {
      return;
    }
    this.activatingRoundId.set(round.id);
    this.roundError.set(null);
    try {
      await this.api.activateAdminRsvpRound(round.id);
      this.announcement.set(`Rodada "${round.name}" ativada.`);
      await this.loadAll();
    } catch (cause) {
      this.roundError.set(toApiError(cause).message);
    } finally {
      this.activatingRoundId.set(null);
    }
  }

  protected async saveSettings(event: Event): Promise<void> {
    event.preventDefault();
    if (this.savingSettings()) {
      return;
    }
    const capacity = Number(this.setCapacity());
    if (!Number.isInteger(capacity) || capacity < 1 || capacity > 10000) {
      this.settingsError.set('Informe uma meta de vagas entre 1 e 10000.');
      return;
    }
    this.savingSettings.set(true);
    this.settingsError.set(null);
    try {
      const updated = await this.api.updateAdminEventSettings({
        target_capacity: capacity,
        weight_adult: this.setWeightAdult().trim(),
        weight_child: this.setWeightChild().trim(),
        weight_baby: this.setWeightBaby().trim(),
        age_label_adult: this.setLabelAdult().trim(),
        age_label_child: this.setLabelChild().trim(),
        age_label_baby: this.setLabelBaby().trim(),
      });
      this.syncSettingsForm(updated);
      this.announcement.set('Regras de capacidade e pesos atualizadas.');
      await this.refreshList();
    } catch (cause) {
      this.settingsError.set(toApiError(cause).message);
    } finally {
      this.savingSettings.set(false);
    }
  }

  protected onFileSelected(event: Event): void {
    const file = (event.target as HTMLInputElement).files?.[0] ?? null;
    this.selectedFile.set(file);
    this.importPreview.set(null);
    this.importResult.set(null);
    this.importError.set(null);
  }

  protected async runImportPreview(): Promise<void> {
    const file = this.selectedFile();
    if (!file || this.importBusy()) {
      return;
    }
    this.importBusy.set(true);
    this.importError.set(null);
    this.importResult.set(null);
    try {
      const preview = await this.api.previewGuestsImport(file, file.name);
      this.importPreview.set(preview);
      this.announcement.set(`Prévia concluída: ${preview.rows_checked} linhas conferidas.`);
    } catch (cause) {
      this.importError.set(toApiError(cause).message);
    } finally {
      this.importBusy.set(false);
    }
  }

  protected async runImportCommit(): Promise<void> {
    const file = this.selectedFile();
    if (!file || this.importBusy()) {
      return;
    }
    this.importBusy.set(true);
    this.importError.set(null);
    try {
      const result = await this.api.commitGuestsImport(file, file.name);
      this.importResult.set(result);
      this.importPreview.set(null);
      this.announcement.set(
        `Importação aplicada: ${result.new_families} novas famílias e ${result.new_members} novos convidados.`,
      );
      await this.refreshList();
    } catch (cause) {
      this.importError.set(toApiError(cause).message);
    } finally {
      this.importBusy.set(false);
    }
  }

  protected exportHref(format: 'xlsx' | 'csv'): string {
    return this.api.guestExportUrl({
      format,
      list_status: this.exportStatus(),
      group: this.exportGroup() || null,
    });
  }

  protected inputValue(event: Event): string {
    return (event.target as HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement).value;
  }

  protected checkboxValue(event: Event): boolean {
    return (event.target as HTMLInputElement).checked;
  }

  protected onExportStatusChange(event: Event): void {
    const raw = (event.target as HTMLSelectElement).value;
    this.exportStatus.set(raw ? (raw as GuestListStatus) : null);
  }

  protected onFamListStatusChange(event: Event): void {
    this.famListStatus.set((event.target as HTMLSelectElement).value as GuestListStatus);
  }

  protected onMemAgeChange(event: Event): void {
    this.memAge.set((event.target as HTMLSelectElement).value as AgeBracket);
  }

  protected onMemRsvpChange(event: Event): void {
    this.memRsvp.set((event.target as HTMLSelectElement).value as RsvpStatus);
  }

  private currentFilterQuery() {
    return {
      list_status: this.listStatusFilter(),
      priority: this.priorityFilter(),
      rsvp_status: this.rsvpFilter(),
      needs_reconfirmation: this.reconfirmOnly(),
      q: this.activeQuery() || null,
    };
  }

  private syncSettingsForm(settings: EventSettings): void {
    this.settings.set(settings);
    this.setCapacity.set(String(settings.target_capacity));
    this.setWeightAdult.set(settings.weight_adult);
    this.setWeightChild.set(settings.weight_child);
    this.setWeightBaby.set(settings.weight_baby);
    this.setLabelAdult.set(settings.age_label_adult);
    this.setLabelChild.set(settings.age_label_child);
    this.setLabelBaby.set(settings.age_label_baby);
  }
}
