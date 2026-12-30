// Gera o cabeçalho CSP a partir do HTML final: cada script inline vira um hash SHA-256, sem 'unsafe-inline'.
// O HTML é lido por um parser de verdade (o do jsdom, que segue a especificação): regex erra em casos como
// `</script >` ou comentários aninhados, e o hash precisa bater com o que o navegador vê.
import { createHash } from 'node:crypto';
import { readFile, readdir, writeFile } from 'node:fs/promises';
import { join } from 'node:path';
import { JSDOM } from 'jsdom';

const [, , siteDir, outputFile, conviteOutputFile] = process.argv;
if (!siteDir || !outputFile) {
  throw new Error('Uso: node csp.mjs <pasta-do-site> <arquivo-de-saida> [arquivo-convite]');
}

const hash = (source) => `'sha256-${createHash('sha256').update(source, 'utf8').digest('base64')}'`;
const NOT_SCRIPT_TYPE = /^application\/(ld\+)?json$/i;
const scripts = new Set();

/** Todos os elementos, inclusive os de dentro de <template>, que ficam fora da árvore principal. */
function* elements(root) {
  for (const element of root.querySelectorAll('*')) {
    yield element;
    if (element.localName === 'template') yield* elements(element.content);
  }
}

const files = (await readdir(siteDir, { recursive: true })).filter((name) => name.endsWith('.html'));
if (files.length === 0) {
  throw new Error(`Nenhum HTML encontrado em ${siteDir}`);
}
for (const name of files) {
  // Sem runScripts, o jsdom só monta a árvore: nenhum script do build é executado aqui.
  const { document } = new JSDOM(await readFile(join(siteDir, name), 'utf8')).window;
  for (const element of elements(document)) {
    if (element.localName === 'script') {
      const type = (element.getAttribute('type') ?? '').trim();
      if (element.hasAttribute('src') || NOT_SCRIPT_TYPE.test(type)) continue;
      const body = element.textContent ?? '';
      if (body.length > 0) scripts.add(hash(body));
    }
    if (element.getAttributeNames().some((attribute) => /^on[a-z]+$/i.test(attribute))) {
      throw new Error(`${name} tem um atributo on*= inline, que a CSP bloquearia. Remova-o do build.`);
    }
  }
}

const baseDirectives = [
  "default-src 'none'",
  "base-uri 'self'",
  "connect-src 'self'",
  "font-src 'self'",
  "form-action 'self'",
  "frame-ancestors 'none'",
  // data: atende ao QR Code do Pix.
  "img-src 'self' data:",
  "manifest-src 'self'",
  "object-src 'none'",
  ["script-src 'self'", ...[...scripts].sort()].join(' '),
  // O Angular injeta os estilos dos componentes em <style>; numa página estática não há como usar nonce.
  "style-src 'self' 'unsafe-inline'",
  "worker-src 'self'",
];

await writeFile(outputFile, `add_header Content-Security-Policy "${baseDirectives.join('; ')}" always;\n`);
if (conviteOutputFile) {
  // Só /convite libera o iframe oficial do Instagram do espaço da festa.
  const convitePolicy = [...baseDirectives, 'frame-src https://www.instagram.com'].join('; ');
  await writeFile(conviteOutputFile, `add_header Content-Security-Policy "${convitePolicy}" always;\n`);
}
console.log(`CSP gerada: ${files.length} HTML, ${scripts.size} script(s) inline.`);
