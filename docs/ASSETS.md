# Desenhos, música e sons

Nada aqui vem de fora: os noivos, a cidade, os produtos, a trilha e os efeitos são feitos em código, com arte e
composição próprias. Não há vídeo, sprite nem música para baixar, e o site inteiro continua nítido em qualquer tela.

Se for mexer, mantenha a regra: arte original "no estilo RPG 16-bit", sem copiar personagem, logotipo ou melodia de jogo
existente.

## Onde fica cada coisa

Os caminhos são de `frontend/src/app/`.

| O quê | Onde | Aparece em |
| --- | --- | --- |
| John e Laila | `shared/art/couple-sprites.json` | História, PRESS START, pagamento confirmado, Quadro dos Apoiadores e prévia do WhatsApp |
| Os 27 produtos | `shared/art/items/`, reunidos em `shared/art/item-sprites.ts` | Lojinha, Mochila e mural |
| Cores da cidade | `shared/art/world-palette.ts` | História, PRESS START e lembrança do quadro |
| As três fases da história | `features/scroll-world/` | Página inicial |
| Tela de título | `features/press-start/title-scene*` | PRESS START |
| Quadro dos Apoiadores | `features/quadro/` | `/quadro` e a lembrança que o convidado baixa |
| Trilha em quatro camadas e efeitos | `core/audio/` | Site inteiro |
| Prévia do WhatsApp | `frontend/public/assets/og-image.png`, desenhada por `scripts/generate_og_image.py` | Link compartilhado |

## Como o pixel art é escrito

Cada linha de texto é uma linha de pixels e cada letra, uma cor da paleta. O ponto é transparente:

```text
..kk..
.kYYk.
.kYYk.
..kk..
```

- **Noivos:** quadros de 32x48. John (1,74 m) ocupa as 48 linhas e Laila (1,61 m) começa 4 abaixo, com os pés dos dois na
  última. Ele anda para a direita e ela, para a esquerda.
- **Poses dos noivos:** cada uma tem um nome no arquivo. A de espanto é `surprised`: a da Laila aparece no pedido de
  casamento e as dos dois, no quadro, quando o valor não chega ao mínimo. Na do John, só o rosto muda em relação a
  `front`. Pose nova entra também nos tipos de `shared/art/couple-sprites.ts` e, para usar no quadro, nos de
  `shared/ui/couple.ts`.
- **Produtos:** 32x32, com o nome igual ao campo `sprite` do `backend/data/catalog.json`. Item novo no catálogo sem
  desenho aparece como um pacote de presente até alguém desenhar.

Os testes conferem tamanho, paleta, pés no chão, a diferença de altura dos dois e se todo item do catálogo tem desenho.

## O Quadro dos Apoiadores

Os arquivos ficam em `features/quadro/`:

| Para trocar | Mexa em |
| --- | --- |
| A cena: moldura, parede de nomes, foto e faixa do nome | `quadro-preview.html` e `quadro-preview.css` |
| Os nomes do fundo e a data da foto | `quadro-scene.ts` |
| Em cada faixa de valor, a frase, a pose dos noivos, os enfeites e a chuva de pixels | `quadro-tiers.ts` |
| O convite no lugar do nome e o título de quem deixou em branco | `quadro-name.ts` |
| A lembrança em PNG, que o convidado baixa depois de pagar | `quadro-canvas-export.ts` |
| O título e o texto da prévia do link | `TITLE` e `DESCRIPTION`, em `quadro.ts` |

- **Os nomes do fundo são inventados.** Nenhum vem da API, e a página aparece em buscadores. Se um deles for o de um
  convidado de verdade, troque.
- **O tamanho do nome do convidado depende só do texto**, nunca do valor. A conta usa as medidas da fonte Jersey 10: se
  trocar a fonte, refaça as de `quadro-name.ts` e mude o nome dela em `quadro-canvas-export.ts`.
- **A lembrança é outro desenho.** Tem 1080x1350 e é feita no aparelho do convidado, sem passar pelo servidor. Os
  noivos, os nomes do fundo e a data vêm dos mesmos arquivos, mas a moldura, as cores e as medidas estão escritas de
  novo nela. Mudou a cena da tela, mude a lembrança também.

## Trocou a arte dos noivos? Refaça a prévia

A imagem que aparece ao colar o link no WhatsApp usa os mesmos sprites e serve a todas as páginas, inclusive `/quadro`.
Na raiz do projeto:

```bash
uv run scripts/generate_og_image.py
```

O CI roda o mesmo script com `--check` e reprova se a imagem publicada não for a que ele desenha. Ela tem 1200x630, e os
noivos, os nomes e a data ficam no quadrado central, porque o WhatsApp às vezes corta a prévia.

O WhatsApp guarda a prévia de um link por bastante tempo, e a Cloudflare guarda a imagem por até 7 dias. Depois de trocar
a imagem com o site no ar, limpe o cache da Cloudflare (veja [DEPLOY.md](DEPLOY.md)).
