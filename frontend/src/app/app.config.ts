import { registerLocaleData, ViewportScroller } from '@angular/common';
import localePt from '@angular/common/locales/pt';
import {
  type ApplicationConfig,
  isDevMode,
  LOCALE_ID,
  provideBrowserGlobalErrorListeners,
} from '@angular/core';
import { provideClientHydration, withNoIncrementalHydration } from '@angular/platform-browser';
import {
  provideRouter,
  RouteReuseStrategy,
  withComponentInputBinding,
  withInMemoryScrolling,
  withNavigationErrorHandler,
  withRouterConfig,
} from '@angular/router';
import { provideServiceWorker, SwRegistrationOptions } from '@angular/service-worker';

import { HomeReuse, routes } from './app.routes';
import { provideAudio } from './core/audio/provide-audio';
import { SectionScroller } from './core/stage/section-scroller';
import { recoverNavigation } from './shell/recover-navigation';

registerLocaleData(localePt);

function isCheckinPwaRoute(): boolean {
  return (
    !isDevMode() && typeof location !== 'undefined' && location.pathname.startsWith('/checkin')
  );
}

class CheckinSwOptions extends SwRegistrationOptions {
  override enabled = isCheckinPwaRoute();
  override registrationStrategy = 'registerWhenStable:5000';
}

export const appConfig: ApplicationConfig = {
  providers: [
    provideBrowserGlobalErrorListeners(),
    provideRouter(
      routes,
      withComponentInputBinding(),
      withInMemoryScrolling({ anchorScrolling: 'enabled', scrollPositionRestoration: 'enabled' }),
      // Um link para `#lojinha` rola até ela mesmo com o fragmento já na URL.
      withRouterConfig({ onSameUrlNavigation: 'reload' }),
      withNavigationErrorHandler(recoverNavigation),
    ),
    { provide: RouteReuseStrategy, useExisting: HomeReuse },
    { provide: ViewportScroller, useExisting: SectionScroller },
    // A hidratação incremental injetaria scripts inline, que a CSP do nginx bloqueia.
    provideClientHydration(withNoIncrementalHydration()),
    // O Service Worker offline existe apenas na tela de recepção (/checkin), sem deixar cache nas páginas públicas.
    provideServiceWorker('ngsw-worker.js', new CheckinSwOptions()),
    provideAudio(),
    { provide: LOCALE_ID, useValue: 'pt-BR' },
  ],
};
