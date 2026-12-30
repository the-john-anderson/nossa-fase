import { Component } from '@angular/core';
import { RouterLink } from '@angular/router';

import { Icon } from '../shared';

/** Código do site, aberto para quem quiser ver, copiar a ideia ou apontar um erro. */
const REPOSITORY_URL = 'https://github.com/the-john-anderson/nossa-fase';

@Component({
  selector: 'app-footer',
  imports: [Icon, RouterLink],
  template: `
    <footer data-testid="site-footer">
      <div class="page inner">
        <div class="meta">
          <p class="couple">
            <pm-icon name="heart" />
            <span>John &amp; Laila • 29 de Maio de 2027</span>
          </p>
          <p class="note">Presentes simbólicos de casamento.</p>
        </div>
        <div class="links">
          <a class="invite-link" href="/convite" data-testid="footer-invite">Confirmar presença</a>
          <nav class="legal" aria-label="Informações legais">
            <a routerLink="/privacidade">Política de Privacidade</a>
            <a routerLink="/termos">Termos de Uso</a>
          </nav>
        </div>
        <a
          class="open-source"
          data-testid="open-source"
          [href]="repository"
          rel="noopener noreferrer"
        >
          <span class="love"> Eu <pm-icon name="heart" /><span class="sr-only">amo</span> </span
          >&ngsp;
          <span class="code"
            >código aberto<span class="sr-only">: veja o deste site no GitHub</span></span
          >
        </a>
      </div>
    </footer>
  `,
  styleUrl: './footer.css',
})
export class Footer {
  protected readonly repository = REPOSITORY_URL;
}
