// Passo final do build estático: grava a URL pública nas metatags Open Graph (o WhatsApp exige URL absoluta),
// anuncia no HTML o código de cada página de entrada, separa o que os buscadores podem mostrar, confere os
// arquivos que o nginx espera e se as páginas legais dizem a verdade sobre este build.
// Por último, atualiza no manifesto do service worker o hash do HTML trocado aqui.
// As variáveis de ambiente estão descritas em site-config.mjs.
import { createHash } from 'node:crypto';
import { readdir, readFile, writeFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';

import { legal, missingLegal, SITE_URL_PLACEHOLDER, siteUrl } from './site-config.mjs';

const CSR_FALLBACK = 'index.csr.html';
/** O mesmo fallback, sem o noindex: o nginx o serve em /quadro/pedido/. */
const QUADRO_FALLBACK = 'quadro.csr.html';
const PRIVACY = 'privacidade/index.html';
const TERMS = 'termos/index.html';
const QUADRO = 'quadro/index.html';
/** Páginas de entrada, pelo seletor do componente, que o Angular mantém no JavaScript do build. */
const ENTRIES = new Map([
  ['app-home', ['index.html', 'lojinha/index.html', 'mural/index.html']],
  ['app-quadro', [QUADRO]],
]);
const PRERENDERED = [...[...ENTRIES.values()].flat(), PRIVACY, TERMS];
const ROBOTS = /<meta name="robots" content="([^"]*)"\s*\/?>/g;
const outDir = fileURLToPath(new URL('../dist/nossa-fase/browser/', import.meta.url));

const files = (await readdir(outDir, { recursive: true })).map((file) =>
  file.replaceAll('\\', '/'),
);

const missing = [CSR_FALLBACK, ...PRERENDERED].filter((file) => !files.includes(file));
if (missing.length > 0) {
  throw new Error(`O build não gerou: ${missing.join(', ')}.`);
}

const pages = new Map();
for (const file of [PRIVACY, TERMS]) {
  pages.set(file, await readFile(outDir + file, 'utf8'));
}

// O HTML pré-renderizado e o JavaScript precisam dizer o mesmo sobre quem responde pelos dados.
for (const [file, html] of pages) {
  for (const [name, value] of Object.entries(legal)) {
    if (value && !html.includes(value.replaceAll('&', '&amp;'))) {
      throw new Error(
        `${name} não apareceu em ${file}. O "ng build" precisa rodar por scripts/ng-build.mjs ` +
          '("npm run build" já faz isso).',
      );
    }
  }
}
if (missingLegal.length > 0) {
  console.warn(
    `${missingLegal.join(' e ')} sem valor: /privacidade e /termos saem com o aviso de preenchimento.`,
  );
}

const scripts = new Map();
for (const file of files.filter((name) => name.endsWith('.js'))) {
  scripts.set(file, await readFile(outDir + file, 'utf8'));
}

// Cada página é um pedaço à parte, que o navegador só descobriria depois de baixar e rodar o principal.
// Anunciado no HTML, ele baixa junto: o PRESS START e o campo de valor do quadro respondem antes.
for (const [selector, pagesOfEntry] of ENTRIES) {
  const mark = new RegExp(`\\[\\[["'\`]${selector}["'\`]\\]\\]`);
  const entryScripts = [...scripts.keys()].filter((file) => mark.test(scripts.get(file)));
  if (entryScripts.length !== 1) {
    throw new Error(`Esperava um arquivo com ${selector} e achei ${entryScripts.length}.`);
  }
  const preloads = new Set(entryScripts);
  for (const file of preloads) {
    for (const [, name] of scripts
      .get(file)
      .matchAll(/(?:from|import)\s*["']\.\/([\w.-]+\.js)["']/g)) {
      if (!name.startsWith('main-')) {
        preloads.add(name);
      }
    }
  }
  for (const file of pagesOfEntry) {
    const html = await readFile(outDir + file, 'utf8');
    const links = [...preloads]
      .filter((name) => !html.includes(`rel="modulepreload" href="${name}"`))
      .map((name) => `<link rel="modulepreload" href="${name}">`)
      .join('');
    const [before, after, ...rest] = html.split('</title>');
    if (after === undefined || rest.length > 0) {
      throw new Error(`Não achei onde anunciar o código de ${selector} em ${file}.`);
    }
    await writeFile(outDir + file, `${before}</title>${links}${after}`);
  }
}

// Só o quadro aparece em buscadores. Eles leem o HTML antes do JavaScript, então a marca certa sai daqui.
for (const file of [CSR_FALLBACK, ...PRERENDERED]) {
  const html = await readFile(outDir + file, 'utf8');
  const expected = file === QUADRO ? 'index, follow' : 'noindex, nofollow';
  const found = [...html.matchAll(ROBOTS)].map(([, content]) => content);
  if (found.join(' | ') !== expected) {
    throw new Error(
      `${file} deveria sair com robots "${expected}" e saiu com "${found.join(' | ')}".`,
    );
  }
  if (file === CSR_FALLBACK) {
    await writeFile(
      outDir + QUADRO_FALLBACK,
      html.replace(ROBOTS, '<meta name="robots" content="index, follow">'),
    );
    files.push(QUADRO_FALLBACK);
  }
}

// A Política de Privacidade promete a lista completa do que o site grava no navegador.
const storageKeys = new Set();
for (const script of scripts.values()) {
  for (const [, key] of script.matchAll(/["'`](nossafase\.[a-z][a-z.-]*)["'`]/g)) {
    storageKeys.add(key);
  }
}
const undeclared = [...storageKeys].filter((key) => !pages.get(PRIVACY).includes(`>${key}<`));
if (storageKeys.size === 0 || undeclared.length > 0) {
  throw new Error(
    storageKeys.size === 0
      ? 'Nenhuma chave "nossafase." encontrada no JavaScript: a conferência de /privacidade parou de funcionar.'
      : `Falta declarar em /privacidade o que o site grava no navegador: ${undeclared.join(', ')}. ` +
          'A lista fica em src/app/features/legal/privacy-tables.ts.',
  );
}

if (siteUrl === SITE_URL_PLACEHOLDER) {
  console.warn(`SITE_URL não definida: as metatags Open Graph seguem com ${SITE_URL_PLACEHOLDER}.`);
} else {
  for (const file of files.filter((name) => name.endsWith('.html'))) {
    const html = await readFile(outDir + file, 'utf8');
    await writeFile(outDir + file, html.replaceAll(SITE_URL_PLACEHOLDER, siteUrl));
  }
}
// O `ng build` anota no ngsw.json o SHA-1 de cada arquivo antes das trocas acima. Com o hash antigo, o service worker
// recusaria a versão inteira e /checkin não abriria sem internet.
const ngsw = JSON.parse(await readFile(outDir + 'ngsw.json', 'utf8'));
if (!Object.hasOwn(ngsw.hashTable, `/${CSR_FALLBACK}`)) {
  throw new Error(`/${CSR_FALLBACK} não está no ngsw.json: /checkin não abriria sem internet.`);
}
for (const url of Object.keys(ngsw.hashTable).filter((name) => name.endsWith('.html'))) {
  ngsw.hashTable[url] = createHash('sha1')
    .update(await readFile(outDir + url.slice(1)))
    .digest('hex');
}
await writeFile(outDir + 'ngsw.json', JSON.stringify(ngsw, null, 2));
console.log(`Build final: ${siteUrl} | fallback CSR: ${CSR_FALLBACK}`);
