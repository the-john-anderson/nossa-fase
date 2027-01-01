import { Component } from '@angular/core';
import { RouterLink } from '@angular/router';

import { Icon } from '../../shared';

/** A saída do quadro para o site principal, para quem chegou pelo QR Code da mesa. */
@Component({
  selector: 'app-story-invite',
  imports: [Icon, RouterLink],
  template: `
    <a routerLink="/">
      <pm-icon name="heart" />
      <span>
        <strong>Não conhece nossa história?</strong>
        <small>Ela tem três fases e começa com um botão de Start.</small>
      </span>
      <pm-icon name="arrow-right" />
    </a>
  `,
  styles: `
    :host {
      display: block;
    }
    a {
      --icon-size: 1.5rem;
      display: grid;
      grid-template-columns: auto minmax(0, 1fr) auto;
      align-items: center;
      gap: 1rem;
      padding: 1rem 1.25rem;
      border: 2px solid var(--pm-ink);
      border-radius: var(--shape-card);
      background: linear-gradient(100deg, var(--pm-sky-2), var(--pm-sky-1));
      box-shadow: var(--elevation-2);
      transition: border-radius var(--motion-spatial);
    }
    pm-icon:first-child {
      color: var(--md-tertiary);
    }
    pm-icon:last-child {
      color: var(--md-primary);
    }
    strong,
    small {
      display: block;
    }
    strong {
      font-family: var(--font-display);
      font-size: 1.5rem;
      font-weight: 600;
      line-height: 1.1;
    }
    small {
      margin-top: 0.25rem;
      font-size: var(--text-caption);
      line-height: 1.4;
    }
    @media (hover: hover) {
      a:hover {
        border-radius: var(--shape-card-pressed);
      }
    }
  `,
})
export class StoryInvite {}
