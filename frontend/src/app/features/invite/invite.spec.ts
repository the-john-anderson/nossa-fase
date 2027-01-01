import { Location } from '@angular/common';
import { provideHttpClient } from '@angular/common/http';
import { HttpTestingController, provideHttpClientTesting } from '@angular/common/http/testing';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { ActivatedRoute, convertToParamMap, provideRouter } from '@angular/router';

import { type InviteSession } from '../../core/api/models';
import { provideAudio } from '../../core/audio/provide-audio';
import { GUEST_SESSION_STORAGE_KEY, GuestSessionStore } from '../../core/state/guest-session.store';
import { problemJson } from '../../testing/fixtures';
import { buildIcsContent, googleCalendarUrl } from './ics';
import { Invite } from './invite';

const ROUND_1 = '01980000-0000-7000-8000-000000000001';
const ROUND_2 = '01980000-0000-7000-8000-000000000002';
const FAMILY_ID = '0198a5b2-cafe-7000-8000-000000000001';
const HEAD_ID = '0198a5b2-cafe-7000-8000-000000000002';
const PARTNER_ID = '0198a5b2-cafe-7000-8000-000000000003';

function makeSession(overrides: Partial<InviteSession> = {}): InviteSession {
  return {
    family: {
      id: FAMILY_ID,
      invite_code: 'K7M2P9Q4',
      label: 'Família Silva',
      max_slots: 3,
      members: [
        {
          id: HEAD_ID,
          full_name: 'Ana Silva',
          phone: '21999991111',
          age_bracket: 'adult',
          is_head: true,
          rsvp_status: 'pending',
          last_confirmed_round_id: null,
          last_responded_at: null,
          dietary_restrictions: null,
        },
        {
          id: PARTNER_ID,
          full_name: 'Bruno Silva',
          phone: '21999992222',
          age_bracket: 'adult',
          is_head: false,
          rsvp_status: 'confirmed',
          last_confirmed_round_id: ROUND_1,
          last_responded_at: '2026-12-01T12:00:00Z',
          dietary_restrictions: 'Sem lactose',
        },
      ],
    },
    active_round: {
      id: ROUND_2,
      name: 'Rodada 2',
      sort_order: 2,
      is_active: true,
      created_at: '2027-01-01T00:00:00Z',
    },
    age_labels: {
      baby: 'Bebê (0 a 5 anos)',
      child: 'Criança (6 a 10 anos)',
      adult: 'Adulto (11+ anos)',
    },
    event_info: {
      venue_name: 'Espaço Exemplo',
      address: 'Rua Fictícia, 100 — Rio de Janeiro - RJ',
      event_date: '2027-05-29',
      start_time: '15:00',
      end_time: '21:00',
      timezone: 'America/Sao_Paulo',
      maps: {
        google_maps_url: 'https://maps.google.com/?q=Espaco+Exemplo',
        waze_url: 'https://waze.com/ul?q=Espaco+Exemplo',
        uber_url: 'https://m.uber.com/',
        nine_nine_url: 'https://99app.com/',
      },
      instagram: {
        handle: 'espacoexemplo',
        profile_url: 'https://www.instagram.com/espacoexemplo/',
        embed_url: 'https://www.instagram.com/espacoexemplo/embed',
      },
      parking: {
        description: 'Estacionamento próprio com orientador.',
        spots: 40,
      },
      transit: [{ mode: 'Trem', name: 'Estação Exemplo', distance: '545m' }],
      hotels: [
        {
          name: 'Hotel Exemplo',
          address: 'Rua das Flores, 10',
          phone: '(21) 3333-4444',
          price_range: 'R$ 220–320',
        },
      ],
      dress_code: {
        style: 'Esporte Fino',
        summary: 'Chão de grama e tenda transparente.',
        reserved_colors: [
          { role: 'bride', label: 'Noiva', color_name: 'Branco / Off-white', hex: '#FAF8F5' },
          { role: 'bridesmaids', label: 'Madrinhas', color_name: 'Rosa antigo', hex: '#C98A95' },
          { role: 'groomsmen', label: 'Padrinhos', color_name: 'Cinza claro', hex: '#AEB6C2' },
          { role: 'groom', label: 'Noivo', color_name: 'Cinza escuro', hex: '#3C424D' },
        ],
      },
      rules: ['Cerimônia unplugged (sem celulares no corredor).'],
      planner: {
        name: 'Cerimonialista Exemplo',
        whatsapp_phone: '+55 21 90000-0000',
        whatsapp_url: 'https://wa.me/5521900000000',
      },
    },
    ...overrides,
  };
}

describe('Invite (/convite)', () => {
  let http: HttpTestingController;
  let fixture: ComponentFixture<Invite>;
  let root: HTMLElement;

  async function settle(): Promise<void> {
    await new Promise((resolve) => setTimeout(resolve));
    await fixture.whenStable();
  }

  async function open(
    options: { query?: Record<string, string>; fragment?: string | null } = {},
  ): Promise<void> {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        provideHttpClient(),
        provideHttpClientTesting(),
        provideAudio(),
        {
          provide: ActivatedRoute,
          useValue: {
            snapshot: {
              queryParamMap: convertToParamMap(options.query ?? {}),
              fragment: options.fragment ?? null,
            },
          },
        },
      ],
    });
    http = TestBed.inject(HttpTestingController);
    const query = new URLSearchParams(options.query).toString();
    TestBed.inject(Location).go('/convite', query);
    fixture = TestBed.createComponent(Invite);
    root = fixture.nativeElement as HTMLElement;
    await fixture.whenStable();
  }

  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    http.verify();
  });

  it('sem sessão, pede o código sem expor endereço nem cerimonialista e valida ao enviar', async () => {
    await open();
    http.expectOne('/api/invite/session').flush(problemJson('unauthorized', 401), {
      status: 401,
      statusText: 'Unauthorized',
    });
    await settle();

    expect(root.querySelector('[data-testid="invite-gate"]')).not.toBeNull();
    expect(root.textContent).not.toContain('Espaço Exemplo');
    expect(root.textContent).not.toContain('Cerimonialista Exemplo');

    const input = root.querySelector<HTMLInputElement>('[data-testid="invite-code-input"]');
    expect(input).not.toBeNull();
    if (input) {
      input.value = 'k7m2p9q4';
      input.dispatchEvent(new Event('input', { bubbles: true }));
    }
    await fixture.whenStable();

    root
      .querySelector<HTMLFormElement>('.code-form')
      ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await fixture.whenStable();

    const enter = http.expectOne({ method: 'POST', url: '/api/invite/enter' });
    expect(enter.request.body).toEqual({ invite_code: 'K7M2P9Q4' });
    enter.flush(makeSession());
    await settle();

    expect(root.textContent).toContain('Família Silva');
    expect(TestBed.inject(GuestSessionStore).hasInvite()).toBe(true);
  });

  it('entra automaticamente com ?c= e ?m=, permite reconfirmar, adicionar acompanhante e salvar RSVP', async () => {
    const session = makeSession();
    await open({ query: { c: 'K7M2P9Q4', m: PARTNER_ID } });
    http.expectOne({ method: 'POST', url: '/api/invite/enter' }).flush(session);
    await settle();

    // Bruno já estava confirmado na Rodada 1 -> banner de reconfirmação aparece na Rodada 2
    expect(root.querySelector('[data-testid="reconfirm-banner"]')).not.toBeNull();
    expect(
      root.querySelector(`[data-testid="actor-${PARTNER_ID}"]`)?.getAttribute('aria-pressed'),
    ).toBe('true');

    // 1-clique "Continuo confirmado"
    root.querySelector<HTMLButtonElement>(`[data-testid="reconfirm-${PARTNER_ID}"]`)?.click();
    await fixture.whenStable();
    const reconfirm = http.expectOne({ method: 'PUT', url: '/api/invite/rsvp' });
    expect(reconfirm.request.body).toEqual({
      actor_member_id: PARTNER_ID,
      responses: [
        { member_id: PARTNER_ID, rsvp_status: 'confirmed', dietary_restrictions: 'Sem lactose' },
      ],
      new_companions: [],
    });
    const reconfirmedSession: InviteSession = {
      ...session,
      family: {
        ...session.family,
        members: session.family.members.map((member) =>
          member.id === PARTNER_ID ? { ...member, last_confirmed_round_id: ROUND_2 } : member,
        ),
      },
    };
    reconfirm.flush(reconfirmedSession);
    await settle();
    expect(root.querySelector('[data-testid="reconfirm-banner"]')).toBeNull();

    // Confirmar Ana e adicionar 1 criança acompanhante (sem telefone obrigatório)
    root.querySelector<HTMLButtonElement>(`[data-testid="confirm-${HEAD_ID}"]`)?.click();
    root.querySelector<HTMLButtonElement>('[data-testid="add-companion"]')?.click();
    await fixture.whenStable();

    const compName = root.querySelector<HTMLInputElement>('input[id^="comp-name-"]');
    const compAge = root.querySelector<HTMLSelectElement>('select[id^="comp-age-"]');
    if (compName && compAge) {
      compName.value = 'Lucas Silva';
      compName.dispatchEvent(new Event('input', { bubbles: true }));
      compAge.value = 'child';
      compAge.dispatchEvent(new Event('change', { bubbles: true }));
    }
    await fixture.whenStable();

    root
      .querySelector<HTMLFormElement>('.rsvp-form')
      ?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    await fixture.whenStable();

    const submit = http.expectOne({ method: 'PUT', url: '/api/invite/rsvp' });
    expect(submit.request.body).toMatchObject({
      actor_member_id: PARTNER_ID,
      new_companions: [
        {
          full_name: 'Lucas Silva',
          age_bracket: 'child',
          phone: null,
          dietary_restrictions: null,
        },
      ],
    });
    submit.flush(reconfirmedSession);
    await settle();

    expect(root.querySelector('[data-testid="rsvp-saved-cta"]')).not.toBeNull();
    expect(root.querySelector('[data-testid="extra-slot-note"]')?.textContent).toContain(
      'John ou Laila',
    );
  });

  it('bloqueia reconfirmação automática de membro já recusado e direciona à cerimonialista', async () => {
    const base = makeSession();
    const declinedSession: InviteSession = {
      ...base,
      family: {
        ...base.family,
        members: base.family.members.map((member) =>
          member.id === HEAD_ID ? { ...member, rsvp_status: 'declined' } : member,
        ),
      },
    };
    await open();
    http.expectOne('/api/invite/session').flush(declinedSession);
    await settle();

    const notice = root.querySelector('[data-testid="declined-locked-notice"]');
    expect(notice?.textContent).toContain('Sua vaga foi liberada');
    expect(notice?.querySelector('a')?.getAttribute('href')).toBe('https://wa.me/5521900000000');
    expect(root.querySelector(`[data-testid="confirm-${HEAD_ID}"]`)).toBeNull();
  });

  it('abre Saiba Mais pelo fragmento, navega pelas abas no teclado e exibe QR Code e Instagram', async () => {
    const session = makeSession();
    await open({ fragment: 'saiba-mais' });
    http.expectOne('/api/invite/session').flush(session);
    await settle();

    expect(root.querySelector('[data-testid="panel-saiba-mais"]')).not.toBeNull();
    expect(root.querySelector('[data-testid="venue-address"]')?.textContent).toContain(
      'Rua Fictícia, 100',
    );
    expect(root.querySelector('app-dress-code-art svg')).not.toBeNull();
    expect(root.querySelector('app-invite-map svg')).not.toBeNull();
    const iframe = root.querySelector<HTMLIFrameElement>(
      '[data-testid="instagram-embed-host"] iframe',
    );
    expect(iframe?.src).toBe('https://www.instagram.com/espacoexemplo/embed');

    // Teclado ArrowRight vai para Meu QR Code
    const saibaMaisTab = root.querySelector<HTMLButtonElement>('[data-testid="tab-saiba-mais"]');
    saibaMaisTab?.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    await fixture.whenStable();

    expect(root.querySelector('[data-testid="panel-qrcode"]')).not.toBeNull();
    expect(
      root.querySelector<HTMLImageElement>('[data-testid="invite-qr-img"]')?.getAttribute('src'),
    ).toBe('/api/invite/qr.png');
    expect(
      root
        .querySelector<HTMLAnchorElement>('[data-testid="download-qr-png"]')
        ?.getAttribute('href'),
    ).toBe('/api/invite/qr.png');

    // Logout limpa sessão local
    root.querySelector<HTMLButtonElement>('[data-testid="invite-logout"]')?.click();
    await fixture.whenStable();
    http
      .expectOne({ method: 'POST', url: '/api/invite/logout' })
      .flush(null, { status: 204, statusText: 'No Content' });
    await settle();
    expect(TestBed.inject(GuestSessionStore).hasInvite()).toBe(false);
    expect(root.querySelector('[data-testid="invite-gate"]')).not.toBeNull();
  });

  it('tira o código do endereço depois de entrar e preserva os outros parâmetros', async () => {
    await open({ query: { c: 'K7M2P9Q4', m: PARTNER_ID, utm_source: 'whatsapp' } });
    const location = TestBed.inject(Location);
    http.expectOne({ method: 'POST', url: '/api/invite/enter' }).flush(makeSession());
    await settle();

    expect(location.path(true)).toBe('/convite?utm_source=whatsapp');
  });

  it('mantém o código no endereço quando a entrada falha, para dar para tentar de novo', async () => {
    await open({ query: { c: 'K7M2P9Q4' } });
    http
      .expectOne({ method: 'POST', url: '/api/invite/enter' })
      .flush(problemJson('rate-limited', 429), { status: 429, statusText: 'Too Many Requests' });
    await settle();

    expect(TestBed.inject(Location).path(true)).toBe('/convite?c=K7M2P9Q4');
  });

  it('reabrir o link da mesma família usa a sessão e não gasta uma tentativa', async () => {
    localStorage.setItem(GUEST_SESSION_STORAGE_KEY, '1');
    await open({ query: { c: 'k7m2p9q4' } });
    http.expectOne('/api/invite/session').flush(makeSession());
    await settle();

    http.expectNone('/api/invite/enter');
    expect(root.textContent).toContain('Família Silva');
  });

  it('o link de outra família troca a sessão que estava aberta', async () => {
    localStorage.setItem(GUEST_SESSION_STORAGE_KEY, '1');
    await open({ query: { c: 'ABCD2345' } });
    http.expectOne('/api/invite/session').flush(makeSession());
    await settle();

    const enter = http.expectOne({ method: 'POST', url: '/api/invite/enter' });
    expect(enter.request.body).toEqual({ invite_code: 'ABCD2345' });
    const base = makeSession();
    enter.flush({
      ...base,
      family: { ...base.family, invite_code: 'ABCD2345', label: 'Família Souza' },
    });
    await settle();
    expect(root.textContent).toContain('Família Souza');
  });

  it('se sair falhar, avisa e mantém o convite aberto em vez de anunciar a saída', async () => {
    await open();
    http.expectOne('/api/invite/session').flush(makeSession());
    await settle();

    root.querySelector<HTMLButtonElement>('[data-testid="invite-logout"]')?.click();
    await fixture.whenStable();
    http
      .expectOne({ method: 'POST', url: '/api/invite/logout' })
      .flush(problemJson('rate-limited', 429), { status: 429, statusText: 'Too Many Requests' });
    await settle();

    expect(root.querySelector('[data-testid="invite-logout-error"]')?.textContent).toContain(
      'Você ainda não saiu do convite.',
    );
    expect(root.textContent).toContain('Família Silva');
    expect(root.textContent).not.toContain('Você saiu do convite');
    expect(TestBed.inject(GuestSessionStore).hasInvite()).toBe(true);
  });

  it('gera URL válida do Google Agenda e arquivo .ics RFC 5545', () => {
    const info = makeSession().event_info;
    const url = googleCalendarUrl(info);
    expect(url).toContain('calendar.google.com/calendar/render');
    expect(url).toContain(
      '20270529T180000Z%2F20270529T240000Z'
        .replace('240000Z', '000000Z')
        .replace('29T000000Z', '30T000000Z'),
    );

    const ics = buildIcsContent(info);
    expect(ics).toContain('BEGIN:VCALENDAR');
    expect(ics).toContain('DTSTART:20270529T180000Z');
    expect(ics).toContain('DTEND:20270530T000000Z');
    expect(ics).toContain('END:VCALENDAR');
  });
});
