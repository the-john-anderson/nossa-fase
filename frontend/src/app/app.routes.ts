import { inject, Service, type Type } from '@angular/core';
import {
  type ActivatedRouteSnapshot,
  BaseRouteReuseStrategy,
  Router,
  type Routes,
} from '@angular/router';

const BRAND = 'Nossa Fase';
const loadHome = async (): Promise<Type<unknown>> => (await import('./features/home/home')).Home;

/**
 * `/lojinha` e `/mural` são a mesma página de `/`, já apontadas para a seção: também mostram o
 * PRESS START na entrada e, depois do Start, rolam até ela.
 */
export const routes: Routes = [
  {
    path: '',
    pathMatch: 'full',
    title: `John & Laila • 29 de Maio de 2027 | ${BRAND}`,
    loadComponent: loadHome,
  },
  {
    path: 'lojinha',
    title: `Lojinha | ${BRAND}`,
    data: { section: 'lojinha' },
    loadComponent: loadHome,
  },
  {
    path: 'mural',
    title: `Mural de recados | ${BRAND}`,
    data: { section: 'mural' },
    loadComponent: loadHome,
  },
  {
    path: 'mochila',
    title: `Sua Mochila | ${BRAND}`,
    loadComponent: () => import('./features/mochila/mochila').then((m) => m.Mochila),
  },
  {
    path: 'pedido/:id',
    title: `Seu pedido | ${BRAND}`,
    loadComponent: () => import('./features/order-status/order-status').then((m) => m.OrderStatus),
  },
  {
    path: 'quadro',
    title: `Quadro dos Apoiadores | ${BRAND}`,
    loadComponent: () => import('./features/quadro/quadro').then((m) => m.Quadro),
  },
  {
    path: 'quadro/pedido/:id',
    title: `Seu presente no quadro | ${BRAND}`,
    loadComponent: () => import('./features/quadro/quadro-order').then((m) => m.QuadroOrder),
  },
  {
    path: 'devolucao',
    title: `Pedir devolução | ${BRAND}`,
    loadComponent: () => import('./features/refund/refund').then((m) => m.Refund),
  },
  {
    path: 'privacidade',
    title: `Política de Privacidade | ${BRAND}`,
    loadComponent: () => import('./features/legal/privacy').then((m) => m.Privacy),
  },
  {
    path: 'termos',
    title: `Termos de Uso | ${BRAND}`,
    loadComponent: () => import('./features/legal/terms').then((m) => m.Terms),
  },
  {
    path: 'convite',
    title: `Meu Convite | ${BRAND}`,
    loadComponent: () => import('./features/invite/invite').then((m) => m.Invite),
  },
  {
    path: 'saiba-mais',
    redirectTo: () => inject(Router).createUrlTree(['/convite'], { fragment: 'saiba-mais' }),
  },
  {
    path: 'admin',
    title: `Painel dos noivos | ${BRAND}`,
    loadComponent: () => import('./features/admin/admin').then((m) => m.Admin),
  },
  {
    path: 'checkin',
    title: `Recepção e Check-in | ${BRAND}`,
    loadComponent: () => import('./features/checkin/checkin').then((m) => m.Checkin),
  },
  {
    path: '**',
    title: `Página não encontrada | ${BRAND}`,
    loadComponent: () => import('./features/not-found/not-found').then((m) => m.NotFound),
  },
];

/** `/`, `/lojinha` e `/mural` são uma página só: trocar de uma para outra não a recria. */
@Service()
export class HomeReuse extends BaseRouteReuseStrategy {
  override shouldReuseRoute(
    future: ActivatedRouteSnapshot,
    current: ActivatedRouteSnapshot,
  ): boolean {
    return super.shouldReuseRoute(future, current) || (isHome(future) && isHome(current));
  }
}

function isHome({ routeConfig }: ActivatedRouteSnapshot): boolean {
  return routeConfig?.loadComponent === loadHome;
}
