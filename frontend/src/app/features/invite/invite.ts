import { Location } from '@angular/common';
import { Component, computed, DOCUMENT, inject, signal } from '@angular/core';
import { ActivatedRoute, Router, RouterLink } from '@angular/router';

import { ApiClient } from '../../core/api/api-client';
import { toApiError } from '../../core/api/api-error';
import {
  type AgeBracket,
  type CompanionRequest,
  type InviteMember,
  type InviteSession,
  type MemberRsvpRequest,
} from '../../core/api/models';
import { GuestSessionStore } from '../../core/state/guest-session.store';
import { Button, Chip, Icon } from '../../shared';
import { digitsOf, isValidPhone, maskPhone } from '../mochila/br-documents';
import { DressCodeArt } from './dress-code-art';
import { buildIcsContent, formatEventDate, googleCalendarUrl } from './ics';
import { InstagramEmbed } from './instagram-embed';
import { InviteMap } from './invite-map';

type InviteTab = 'rsvp' | 'saiba-mais' | 'qrcode';

interface MemberDraft {
  readonly status: 'confirmed' | 'declined' | null;
  readonly dietary: string;
}

interface CompanionDraft {
  readonly key: number;
  readonly fullName: string;
  readonly ageBracket: AgeBracket;
  readonly phone: string;
  readonly dietary: string;
}

const TABS: readonly { readonly id: InviteTab; readonly label: string }[] = [
  { id: 'rsvp', label: 'Confirmar Presença' },
  { id: 'saiba-mais', label: 'Saiba Mais' },
  { id: 'qrcode', label: 'Meu QR Code' },
];

const RSVP_LABELS: Readonly<Record<InviteMember['rsvp_status'], string>> = {
  pending: 'Aguardando resposta',
  confirmed: 'Confirmado',
  declined: 'Não poderei ir',
};

@Component({
  selector: 'app-invite',
  imports: [Button, Chip, DressCodeArt, Icon, InstagramEmbed, InviteMap, RouterLink],
  templateUrl: './invite.html',
  styleUrl: './invite.css',
})
export class Invite {
  private readonly api = inject(ApiClient);
  private readonly route = inject(ActivatedRoute);
  private readonly router = inject(Router);
  private readonly location = inject(Location);
  private readonly guestSession = inject(GuestSessionStore);
  private readonly document = inject(DOCUMENT);

  protected readonly tabs = TABS;
  protected readonly rsvpLabels = RSVP_LABELS;
  protected readonly formatPhone = maskPhone;
  protected readonly formatEventDate = formatEventDate;
  protected readonly googleCalendarUrl = googleCalendarUrl;

  protected readonly loading = signal(true);
  protected readonly session = signal<InviteSession | null>(null);
  protected readonly activeTab = signal<InviteTab>('rsvp');

  protected readonly codeInput = signal('');
  protected readonly entering = signal(false);
  protected readonly enterError = signal<string | null>(null);

  protected readonly actorMemberId = signal<string | null>(null);
  protected readonly drafts = signal<Readonly<Record<string, MemberDraft>>>({});
  protected readonly companions = signal<readonly CompanionDraft[]>([]);
  protected readonly savingRsvp = signal(false);
  protected readonly reconfirmingId = signal<string | null>(null);
  protected readonly rsvpError = signal<string | null>(null);
  protected readonly savedSuccess = signal(false);
  protected readonly loggingOut = signal(false);
  protected readonly logoutError = signal<string | null>(null);
  protected readonly addressCopied = signal(false);
  protected readonly announcement = signal('');

  private nextCompanionKey = 1;
  private preferredMemberId: string | null = null;

  protected readonly adultMembers = computed(() =>
    (this.session()?.family.members ?? []).filter((member) => member.age_bracket === 'adult'),
  );

  protected readonly remainingSlots = computed(() => {
    const current = this.session();
    if (!current) {
      return 0;
    }
    return Math.max(
      0,
      current.family.max_slots - current.family.members.length - this.companions().length,
    );
  });

  protected readonly awaitingReconfirmation = computed(() => {
    const current = this.session();
    if (!current) {
      return [];
    }
    return current.family.members.filter(
      (member) =>
        member.rsvp_status === 'confirmed' &&
        member.last_confirmed_round_id !== current.active_round.id,
    );
  });

  constructor() {
    const params = this.route.snapshot.queryParamMap;
    const code = params.get('c')?.trim() ?? '';
    const rawMember = params.get('m')?.trim() ?? '';
    this.preferredMemberId = rawMember.length > 0 ? rawMember : null;
    if (this.route.snapshot.fragment === 'saiba-mais') {
      this.activeTab.set('saiba-mais');
    }
    void this.bootstrap(code);
  }

  protected onCodeInput(event: Event): void {
    const input = event.target as HTMLInputElement;
    const normalized = input.value
      .toUpperCase()
      .replace(/[^23456789ABCDEFGHJKLMNPQRSTUVWXYZ]/g, '')
      .slice(0, 8);
    input.value = normalized;
    this.codeInput.set(normalized);
    this.enterError.set(null);
  }

  protected async submitCode(event: Event): Promise<void> {
    event.preventDefault();
    const code = this.codeInput().trim().toUpperCase();
    if (code.length !== 8) {
      this.enterError.set('Informe os 8 caracteres do código do convite.');
      return;
    }
    await this.enterWithCode(code);
  }

  protected selectTab(tab: InviteTab): void {
    this.activeTab.set(tab);
  }

  protected onTabKeydown(event: KeyboardEvent, index: number): void {
    let targetIndex: number | null = null;
    if (event.key === 'ArrowRight') {
      targetIndex = (index + 1) % TABS.length;
    } else if (event.key === 'ArrowLeft') {
      targetIndex = (index - 1 + TABS.length) % TABS.length;
    } else if (event.key === 'Home') {
      targetIndex = 0;
    } else if (event.key === 'End') {
      targetIndex = TABS.length - 1;
    }
    if (targetIndex === null) {
      return;
    }
    event.preventDefault();
    const next = TABS[targetIndex];
    if (!next) {
      return;
    }
    this.activeTab.set(next.id);
    const tabElement = this.document.getElementById(`invite-tab-${next.id}`);
    tabElement?.focus();
  }

  protected selectActor(memberId: string): void {
    this.actorMemberId.set(memberId);
  }

  protected memberDraft(member: InviteMember): MemberDraft {
    return (
      this.drafts()[member.id] ?? {
        status: member.rsvp_status === 'pending' ? null : member.rsvp_status,
        dietary: member.dietary_restrictions ?? '',
      }
    );
  }

  protected setMemberStatus(member: InviteMember, status: 'confirmed' | 'declined'): void {
    if (member.rsvp_status === 'declined' && status === 'confirmed') {
      return;
    }
    const existing = this.memberDraft(member);
    this.drafts.update((all) => ({
      ...all,
      [member.id]: { ...existing, status },
    }));
    this.rsvpError.set(null);
    this.savedSuccess.set(false);
  }

  protected setMemberDietary(member: InviteMember, event: Event): void {
    const value = (event.target as HTMLInputElement).value;
    const existing = this.memberDraft(member);
    this.drafts.update((all) => ({
      ...all,
      [member.id]: { ...existing, dietary: value },
    }));
    this.rsvpError.set(null);
  }

  protected addCompanion(): void {
    if (this.remainingSlots() <= 0) {
      return;
    }
    const key = this.nextCompanionKey++;
    this.companions.update((list) => [
      ...list,
      { key, fullName: '', ageBracket: 'adult', phone: '', dietary: '' },
    ]);
    this.rsvpError.set(null);
    this.savedSuccess.set(false);
  }

  protected removeCompanion(key: number): void {
    this.companions.update((list) => list.filter((item) => item.key !== key));
    this.rsvpError.set(null);
  }

  protected updateCompanionName(key: number, event: Event): void {
    const fullName = (event.target as HTMLInputElement).value;
    this.patchCompanion(key, { fullName });
  }

  protected updateCompanionAge(key: number, event: Event): void {
    const ageBracket = (event.target as HTMLSelectElement).value as AgeBracket;
    this.patchCompanion(key, { ageBracket });
  }

  protected updateCompanionPhone(key: number, event: Event): void {
    const input = event.target as HTMLInputElement;
    const phone = maskPhone(input.value);
    input.value = phone;
    this.patchCompanion(key, { phone });
  }

  protected updateCompanionDietary(key: number, event: Event): void {
    const dietary = (event.target as HTMLInputElement).value;
    this.patchCompanion(key, { dietary });
  }

  protected async reconfirmMember(member: InviteMember): Promise<void> {
    if (this.reconfirmingId() !== null || this.savingRsvp()) {
      return;
    }
    this.reconfirmingId.set(member.id);
    this.rsvpError.set(null);
    try {
      const updated = await this.api.submitInviteRsvp({
        actor_member_id: this.actorMemberId(),
        responses: [
          {
            member_id: member.id,
            rsvp_status: 'confirmed',
            dietary_restrictions: member.dietary_restrictions,
          },
        ],
        new_companions: [],
      });
      this.applySession(updated);
      this.savedSuccess.set(true);
      this.announcement.set(`Presença de ${member.full_name} reconfirmada na rodada atual.`);
    } catch (cause) {
      this.handleRsvpError(cause);
    } finally {
      this.reconfirmingId.set(null);
    }
  }

  protected async saveRsvp(event: Event): Promise<void> {
    event.preventDefault();
    const current = this.session();
    if (!current || this.savingRsvp()) {
      return;
    }

    const responses: MemberRsvpRequest[] = [];
    for (const member of current.family.members) {
      const draft = this.memberDraft(member);
      if (draft.status === null) {
        continue;
      }
      if (member.rsvp_status === 'declined' && draft.status === 'confirmed') {
        this.rsvpError.set(
          `A vaga de ${member.full_name} foi liberada. Fale com a cerimonialista ${current.event_info.planner.name} no WhatsApp para verificar disponibilidade.`,
        );
        return;
      }
      const dietary = draft.dietary.trim() || null;
      responses.push({
        member_id: member.id,
        rsvp_status: draft.status,
        dietary_restrictions: dietary,
      });
    }

    const newCompanions: CompanionRequest[] = [];
    for (const item of this.companions()) {
      const fullName = item.fullName.trim();
      if (!fullName) {
        this.rsvpError.set('Informe o nome completo de todos os acompanhantes adicionados.');
        return;
      }
      const phoneDigits = digitsOf(item.phone);
      if (item.ageBracket === 'adult' && !isValidPhone(phoneDigits)) {
        this.rsvpError.set(
          `Informe um WhatsApp com DDD válido para o acompanhante adulto ${fullName}.`,
        );
        return;
      }
      if (phoneDigits.length > 0 && !isValidPhone(phoneDigits)) {
        this.rsvpError.set(`Telefone inválido para ${fullName}. Informe DDD e número.`);
        return;
      }
      newCompanions.push({
        full_name: fullName,
        age_bracket: item.ageBracket,
        phone: phoneDigits.length > 0 ? phoneDigits : null,
        dietary_restrictions: item.dietary.trim() || null,
      });
    }

    if (responses.length === 0 && newCompanions.length === 0) {
      this.rsvpError.set('Marque a presença de pelo menos uma pessoa ou adicione um acompanhante.');
      return;
    }

    this.savingRsvp.set(true);
    this.rsvpError.set(null);
    try {
      const updated = await this.api.submitInviteRsvp({
        actor_member_id: this.actorMemberId(),
        responses,
        new_companions: newCompanions,
      });
      this.companions.set([]);
      this.applySession(updated);
      this.savedSuccess.set(true);
      this.announcement.set('Confirmação salva com sucesso.');
    } catch (cause) {
      this.handleRsvpError(cause);
    } finally {
      this.savingRsvp.set(false);
    }
  }

  protected async copyAddress(): Promise<void> {
    const address = this.session()?.event_info.address;
    if (!address) {
      return;
    }
    const clipboard = this.document.defaultView?.navigator.clipboard;
    if (!clipboard) {
      return;
    }
    try {
      await clipboard.writeText(address);
      this.addressCopied.set(true);
      this.announcement.set('Endereço copiado para a área de transferência.');
    } catch {
      this.announcement.set('Não foi possível copiar automaticamente. Selecione o endereço acima.');
    }
  }

  protected downloadIcs(): void {
    const info = this.session()?.event_info;
    const win = this.document.defaultView;
    if (!info || !win) {
      return;
    }
    const blob = new Blob([buildIcsContent(info)], { type: 'text/calendar;charset=utf-8' });
    const url = win.URL.createObjectURL(blob);
    const link = this.document.createElement('a');
    link.href = url;
    link.download = 'casamento-john-e-laila.ics';
    this.document.body.append(link);
    link.click();
    link.remove();
    win.URL.revokeObjectURL(url);
  }

  protected async logout(): Promise<void> {
    if (this.loggingOut()) {
      return;
    }
    this.loggingOut.set(true);
    this.logoutError.set(null);
    try {
      await this.api.logoutInvite();
      this.guestSession.clear();
      this.session.set(null);
      this.companions.set([]);
      this.savedSuccess.set(false);
      this.codeInput.set('');
      this.announcement.set('Você saiu do convite neste navegador.');
    } catch (cause) {
      // O cookie continua valendo: dizer que saiu deixaria o convite aberto num computador compartilhado.
      this.logoutError.set(`Você ainda não saiu do convite. ${toApiError(cause).message}`);
    } finally {
      this.loggingOut.set(false);
    }
  }

  protected ageLabel(bracket: AgeBracket): string {
    const labels = this.session()?.age_labels;
    if (!labels) {
      return bracket;
    }
    return labels[bracket];
  }

  protected needsReconfirmation(member: InviteMember): boolean {
    const activeRoundId = this.session()?.active_round.id;
    return (
      member.rsvp_status === 'confirmed' &&
      activeRoundId !== undefined &&
      member.last_confirmed_round_id !== activeRoundId
    );
  }

  private async bootstrap(code: string): Promise<void> {
    this.loading.set(true);
    if (code.length > 0) {
      this.codeInput.set(code.toUpperCase());
      if (!(await this.resumeSession(code.toUpperCase()))) {
        await this.enterWithCode(code.toUpperCase());
      }
      this.loading.set(false);
      return;
    }
    try {
      const existing = await this.api.getInviteSession();
      this.applySession(existing);
    } catch (cause) {
      const error = toApiError(cause);
      if (error.kind === 'unauthorized') {
        this.guestSession.clear();
        this.session.set(null);
      } else {
        this.enterError.set(error.message);
      }
    } finally {
      this.loading.set(false);
    }
  }

  /** Reabrir o link da mesma família usa o cookie e não gasta o limite de tentativas de `/enter`. */
  private async resumeSession(code: string): Promise<boolean> {
    this.guestSession.restore();
    if (!this.guestSession.hasInvite()) {
      return false;
    }
    try {
      const existing = await this.api.getInviteSession();
      if (existing.family.invite_code !== code) {
        return false;
      }
      this.applySession(existing);
      return true;
    } catch {
      return false;
    }
  }

  /** Com o código no endereço, recarregar ou voltar depois de sair abriria o convite de novo. */
  private forgetLinkParams(): void {
    const tree = this.router.parseUrl(this.location.path(true));
    const { queryParamMap } = tree;
    if (!queryParamMap.has('c') && !queryParamMap.has('m')) {
      return;
    }
    tree.queryParams = Object.fromEntries(
      queryParamMap.keys
        .filter((key) => key !== 'c' && key !== 'm')
        .map((key) => [key, queryParamMap.getAll(key)]),
    );
    this.location.replaceState(this.router.serializeUrl(tree), '', this.location.getState());
  }

  private async enterWithCode(code: string): Promise<void> {
    if (this.entering()) {
      return;
    }
    this.entering.set(true);
    this.enterError.set(null);
    try {
      const loaded = await this.api.enterInvite(code);
      this.applySession(loaded);
    } catch (cause) {
      this.enterError.set(toApiError(cause).message);
    } finally {
      this.entering.set(false);
    }
  }

  private applySession(loaded: InviteSession): void {
    this.session.set(loaded);
    this.guestSession.markActive();
    this.forgetLinkParams();
    const nextDrafts: Record<string, MemberDraft> = {};
    for (const member of loaded.family.members) {
      nextDrafts[member.id] = {
        status: member.rsvp_status === 'pending' ? null : member.rsvp_status,
        dietary: member.dietary_restrictions ?? '',
      };
    }
    this.drafts.set(nextDrafts);

    const adults = loaded.family.members.filter((member) => member.age_bracket === 'adult');
    const currentActor = this.actorMemberId();
    if (this.preferredMemberId && adults.some((member) => member.id === this.preferredMemberId)) {
      this.actorMemberId.set(this.preferredMemberId);
      this.preferredMemberId = null;
    } else if (currentActor && adults.some((member) => member.id === currentActor)) {
      this.actorMemberId.set(currentActor);
    } else if (adults.length === 1 && adults[0]) {
      this.actorMemberId.set(adults[0].id);
    } else {
      const head = adults.find((member) => member.is_head);
      this.actorMemberId.set(head?.id ?? adults[0]?.id ?? null);
    }
  }

  private handleRsvpError(cause: unknown): void {
    const error = toApiError(cause);
    if (error.kind === 'unauthorized') {
      this.guestSession.clear();
      this.session.set(null);
      this.enterError.set('Sua sessão do convite expirou. Informe o código novamente.');
      return;
    }
    this.rsvpError.set(error.message);
  }

  private patchCompanion(key: number, changes: Partial<CompanionDraft>): void {
    this.companions.update((list) =>
      list.map((item) => (item.key === key ? { ...item, ...changes } : item)),
    );
    this.rsvpError.set(null);
  }
}
