# Infinite

Assistente pessoal no estilo JARVIS, **só para o Rodrigo**. Conversa por texto
ou voz, pesquisa, lê e escreve arquivos, gera mídia, controla o PC e a casa —
e **pede autorização** antes de qualquer coisa consequente. Não é produto, não
é serviço público e não atende a mais ninguém.

A meta honesta: ser o assistente pessoal mais capaz possível **para o Rodrigo**. Não
é “a IA mais avançada do mundo”. Simulações 3D são preliminares, nunca 100%.

Roda no Windows sem LLM de chat de terceiros. O entendimento (padrões +
classificador TF-IDF) e a LLM do Infinite são deste projeto, com tokenizer e
pesos treinados do zero (`infinite --train`). Whisper e difusão de imagem/vídeo
são extras opcionais, não o cérebro.

O nome é **Infinite**. No modo voz, só responde depois de ouvir “Infinite”
(ou variante próxima). Três clientes do mesmo cérebro, todos neste PC: painel
do computador, PWA do celular e UI do relógio.

```
você: quanto é 17% de 4.320?

  · entendimento: padrões
  → calc(expression='(17/100)*4320')
  Infinite: (17/100)*4320 = 734.4
```

## Índice

1. [Diretrizes](#diretrizes)
2. [Começar](#começar)
3. [Instalador Windows](#instalador-windows)
4. [Painel do computador](#painel-do-computador)
5. [Celular e relógio](#celular-e-relógio)
6. [Arquitetura](#arquitetura)
7. [Cérebro](#cérebro)
8. [Sem internet](#sem-internet) · [Freio e aprovações](#freio-e-aprovações)
9. [Busca](#busca)
10. [Voz](#voz)
11. [Arquivos, código e biblioteca](#arquivos-código-e-biblioteca)
12. [Imagens, vídeo e estúdio](#imagens-vídeo-e-estúdio)
13. [Catálogo de ferramentas](#catálogo-de-ferramentas)
14. [Especialidades](#especialidades)
15. [Integrações](#integrações)
16. [Casa](#casa)
17. [Configuração](#configuração)
18. [Onde os dados ficam](#onde-os-dados-ficam)
19. [Segurança](#segurança)
20. [Como adicionar uma ferramenta](#como-adicionar-uma-ferramenta)
21. [Testes](#testes)
22. [Mapa de arquivos](#mapa-de-arquivos)
23. [Roadmap](#roadmap)

---

## Diretrizes

Aplicadas em código (`src/mapi/directives.py`), não em prompt:

| Diretriz | Efeito |
|---|---|
| Não mentir | Só afirma o que uma ferramenta devolveu, o que está neste PC, ou o que você acabou de dizer |
| Não alucinar | Sem evidência ou admite a dúvida |
| Código novo só com consentimento | Explica para que seria e espera um sim explícito |
| Uso pessoal exclusivo | Existe só para o dono em `[identity].user` |

Humor leve em ~25% das respostas (`[identity].humor`). Nunca em segurança,
ameaça, erro, aprovação ou assunto sério (saúde, luto, dinheiro, risco).

---

## Começar

Python 3.11+ (o ambiente atual usa 3.14). GPU NVIDIA ajuda o treino e a geração,
mas o NLU responde sozinho sem treino.

```powershell
cd C:\Users\rodri\Mapi
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -e ".[server,desktop,voice,docs,pc,archives,generation]"
infinite --doctor
infinite --train            # opcional; LLM própria (~10 min na RTX 3060 Ti)
infinite --train-web --cycles 1000   # estuda na internet (sem Wikipedia) e em seguida treina a LLM
infinite                    # REPL
infinite "quanto é 17% de 4.320?"
infinite --desktop          # painel + hub (PC, celular, relógio)
infinite --voice            # wake word + microfone
infinite --serve            # só o hub, sem painel
```

O comando `mapi` continua como alias de `infinite`.

### Extras (`pip install -e ".[…]"`)

| Extra | Pacotes | Para quê |
|---|---|---|
| `server` | FastAPI, uvicorn, cryptography, qrcode | Hub HTTPS, PWA, aprovações remotas |
| `desktop` | PySide6 | Painel deste PC |
| `voice` | sounddevice, numpy, faster-whisper, pyttsx3, transformers | STT + TTS |
| `docs` | pypdf, av, olefile, xlrd | PDF, Office legado, áudio/vídeo |
| `pc` | psutil | CPU, RAM, disco, bateria |
| `archives` | py7zr, rarfile | 7z e RAR |
| `generation` | diffusers, transformers, accelerate | Imagem e vídeo por difusão |
| `vision` | opencv-python | Webcam extra |
| `build` | PyInstaller | Gerar o executável |

Dependências sempre presentes: `httpx`, `sympy`, `pint`, `torch`, `Pillow`.

### REPL

| Comando | Função |
|---|---|
| `/ajuda` | esta lista |
| `/memoria` | últimos fatos |
| `/diario` | resumo de hoje |
| `/auditoria` | integridade do log |
| `/limpar` | histórico da sessão |
| `/sair` | encerra |

### Flags

| Flag | Função |
|---|---|
| `--desktop` | Painel PySide6 + hub |
| `--serve` | Só o hub (`/pc`, `/`, `/watch`) |
| `--voice` | Escuta contínua com wake word |
| `--speak TEXTO` | Fala e sai |
| `--doctor` | Diagnóstico |
| `--hud` | Faixa sempre visível com estado e campo de comando |
| `--train` | Treina a LLM própria e os vetores da busca vetorial |
| `--train-vectors` | Treina só os vetores (segundos) |
| `--prepare-offline` | Baixa os modelos de voz para usar depois sem internet |
| `--steps N` / `--size mini\|pequeno\|medio\|grande` | Treino |
| `--host` / `--port` / `--no-tls` | Hub |
| `--root PASTA` | Raiz do projeto |

No executável instalado, abrir `Infinite.exe` sem argumentos sobe o painel.

---

## Instalador Windows

Pacote: `Infinite.exe` (painel) + `InfiniteCMD.exe` (CLI) via PyInstaller
onedir. Instalador Inno Setup 7: `dist/installer/Infinite-Setup-v1.0.0.exe`.

- Instala em `C:\Program Files\Infinite` (somente leitura).
- Dados graváveis em `%LOCALAPPDATA%\Infinite` (memória, diário, modelos,
  gerações, biblioteca, TLS). `Program Files` não é gravável.
- Override: variável `INFINITE_DATA`.
- Atalhos: painel, hub, voz, diagnóstico.

Não reconstrua o instalador a cada mudança de código; use `infinite --desktop`
no repositório enquanto desenvolve.

---

## Painel do computador

`infinite --desktop` (ou `Infinite.exe`). Fusion, tema teal.

| Página | O que faz |
|---|---|
| Início | Status do cérebro, NLU, LLM, internet, aparelhos |
| Conversar | Mesmo agente do celular/relógio |
| Buscar | Um campo, uma lista (Ctrl+K / Ctrl+F) |
| Aparelhos | Pareamento, QR, código de 6 dígitos, URLs |
| Memória | Fatos e diário |
| Ajustes | Humor, wake word, TTS, provedor de busca, conversas passadas → `config.local.toml` |
| Diagnóstico | O que está no ar |

### Chat — interruptores

| Caixa | Papel |
|---|---|
| Internet | Busca web neste chat |
| Imagens | Busca de imagens públicas, criação de imagens |
| Vídeos | Achar vídeos públicos, criação de videos |
| Conversas | Citar chats passados |
| Ao vivo | Como o GPT-Live-1: ack falado e busca no fundo; **não chuta** o resultado |
| Falar a resposta | TTS local (MMS ou SAPI). Não clona voz |

Ajustes **não** desligam `personal_only`.

### Busca local (Ctrl+K)

Filtros: Tudo, Conversas, Memória, Diário, Documentos, Imagens, Vídeos,
Elementos, Estúdio (vozes SAPI, apresentadores, templates), Áudio,
Ferramentas, Código. Não pesquisa a web — isso é o chat.

---

## Celular e relógio

```powershell e cmd
infinite --desktop    # ou --serve
```

O terminal (e a página Aparelhos) mostra QR + código de 6 dígitos:

| Cliente | URL |
|---|---|
| Este PC | `https://127.0.0.1:8765/pc` (pareamento automático) |
| Celular | `https://<LAN>:8765/` — aceite o certificado, instale a PWA |
| Relógio | `https://<LAN>:8765/watch` — Wear OS / Galaxy Watch no navegador |

No Apple Watch a PWA não roda. Instale no iPhone; aprovações chegam como
notificação e aparecem no relógio.

TLS na LAN por padrão. `--no-tls` quebra microfone/câmera no celular.
`[identity].personal_only = true` bloqueia acesso de fora da LAN mesmo se
`allow_public = true`. **Nunca faça port-forward** desta porta.

`deploy/` descreve uma VM própria (não hospedagem compartilhada). O uso
previsto continua sendo **esta máquina**.

---

## Arquitetura

```
PC (painel/REPL) · celular (PWA) · relógio (/watch)
      ↓  LAN, pareamento, token
orquestrador neste computador
      ├── memória SQLite + FTS5
      ├── diário Markdown
      └── auditoria encadeada por hash
      ↓
cérebro (padrões → classificador → LLM própria, se treinada)
      ↓
freio (policy.toml → aprovação → auditoria)
      ↓
ferramentas (web, arquivos, shell, casa, mídia, estúdio, busca ao vivo…)
```

O freio **não está no cérebro**. Mesmo com entendimento errado ou modelo
insistindo, o `Broker` consulta `config/policy.toml`.

Fluxo de um turno (`agent.py`): entender → completar o que falta → (consentimento
de código, se precisar) → autorizar → executar → montar a resposta **a partir do
resultado real**. Nada é inventado no lugar da ferramenta.

---

## Cérebro

Três camadas, todas deste projeto (`src/mapi/llm.py`):

1. **Padrões** (`intents.py`) — regras em português com extratores (caminhos com
   espaço, `4.320` / `2,5`, URLs, apps). Alta confiança; já devolvem argumentos.
2. **Classificador** (`nlu.py`) — TF-IDF em Python puro sobre as frases de
   exemplo. Abreviações viram palavras (`vc` → `você`); números por extenso
   viram algarismos. Decide sozinho acima de `[brain].trust` (0,85).
3. **LLM própria** (`lm/`) — transformer decoder (RoPE, RMSNorm, SwiGLU),
   tokenizer BPE, treino do zero. Entra quando o classificador hesita. Responde
   `<|call|>{"name":…}`, texto, ou `nenhum`. Argumentos que ela sugerir só entram
   se estiverem na frase.

Sem checkpoint em `data/modelos/infinite`, o NLU responde sozinho. Isso é
esperado, não um erro.

`infinite --train` monta o corpus a partir do catálogo (frases com ruído), do
README, das especialidades, de `train_from_web` e de `data/corpus`. Coloque
textos (qualquer formato do `read_document`) e diálogos `*.jsonl`
`{"user":"...","assistant":"..."}` e treine de novo.

Whisper (fala→texto) e os pesos de difusão **não** são a LLM de chat.

### Aprendizado no uso

Além do treino (`--train`) e das atualizações de código, o Infinite aprende
enquanto é usado (`src/mapi/learning.py`), sem esperar o próximo treino:

| O que aprende | Como | Exemplo |
|---|---|---|
| Frases suas | Pedido entendido com dúvida (classificador ou LLM) + ferramenta que rodou bem + você seguiu sem reclamar = 1 ponto. Com 2 pontos a frase entra no classificador | “confere a máquina pra mim” passa a ser entendido de primeira, sem consultar a LLM |
| Atalhos | Você ensina; só aceita se já souber fazer o lado direito | `quando eu disser bora trabalhar, faça abra o cursor` |
| Fatos sobre você | Frase em que você conta algo estável vai para a memória, com aviso | “eu moro em Curitiba” → “Anotei na memória: …” |

- **Corrigir:** “não era isso” logo depois de uma resposta desfaz o que foi
  aprendido com aquela frase e bloqueia o par frase → ferramenta.
- **Ver:** “o que você aprendeu?” lista atalhos, frases, fatos e correções.
- **Apagar:** “esqueça o atalho bora trabalhar”.
- **Levar para a LLM:** o próximo `infinite --train` inclui frases e atalhos
  aprendidos no corpus (aparecem como “diálogos seus”).

Fica em `data/aprendizado.db`; desliga em `[learning] enabled = false`.
Limites assumidos: os pesos da LLM não mudam durante a conversa (só no
`--train`); nada é aprendido de página web, arquivo ou e-mail, só do que você
escreveu ou falou; uma frase entendida errado que você não corrigir duas vezes
será aprendida errada, e “não era isso” ou “esqueça…” a remove.

---

## Sem internet

O Infinite **não precisa de internet para funcionar** (`src/mapi/offline.py`).
O cérebro, a memória, os arquivos, as contas, os lembretes, o controle do PC, a
automação de interface, os subagentes e o hub da LAN são locais. A rede só
entra nas ferramentas de consulta, e sem ela o Infinite não trava nem inventa:

| Situação | O que acontece |
|---|---|
| Pergunta já feita com rede | Repete a resposta guardada, com a data, avisando que pode estar desatualizada |
| Pergunta parecida com uma guardada | Mostra a guardada e diz qual era a pergunta |
| Pergunta nova de conhecimento | Procura na memória, nas conversas e no que estudou; se não houver nada, diz isso |
| Ação que só existe com rede (e-mail, download, instalar) | Avisa na hora, sem pedir autorização à toa |
| Rede no ar, mas a busca falhou | Mostra a resposta guardada junto com o erro |

Com rede, cada consulta que dá certo (`web_search`, `wiki`, `web_fetch`, `geo`,
`maps_search`…) fica em `data/offline.db` (as 500 mais recentes).

```toml
[network]
mode = "auto"       # auto mede sozinho | offline nunca usa a rede | online não mede
cache = true
cache_max = 500
```

Voz sem rede: o Whisper carrega o modelo já baixado sem conferir nada na
internet; a fala usa o MMS se estiver no PC, senão a voz do Windows. Para
deixar tudo pronto enquanto há rede: `infinite --prepare-offline`.
`infinite --doctor` mostra o estado da internet e o que está pronto para o uso
offline. O HUD mostra “sem internet” na linha de estado.

O que continua exigindo rede: buscar algo novo na web, `--train-web`, e-mail,
downloads, instalar pacotes e baixar pela primeira vez os modelos de voz e de
geração de imagem.

---

## Freio e aprovações

| Nível | Significado | Exemplos |
|---|---|---|
| 0 | automático | buscar, ler, calcular, listar |
| 1 | automático + registrado | salvar fato, escrever em pasta permitida, abrir app |
| 2 | **pede autorização** | shell, Python, e-mail, WhatsApp, ligar luz |
| 3 | autorização + código digitado | fechadura, alarme, portão, destrutivo |

Edite `config/policy.toml`. `paths_allow` / `paths_deny` e `allow` / `deny` de
comando são verificados **antes** da pergunta. Ferramenta sem regra é negada
(`[defaults] unknown_tool`). Um teste falha se o registro e a política
divergirem.

```toml
[approvals]
provider = "remote"    # botões no celular/relógio (padrão)
timeout_seconds = 180
# provider = "console"   # terminal
# provider = "telegram"  # legado
```

Sem resposta no timeout = negado.

---

## Busca

A busca do Infinite **não é um clone** de nenhum app. Cada superfície pública e privada
inspirou um analog **neste PC**. Sem engenharia reversa de binário.

### O que o Infinite tem

| Pedido | Ferramenta | Papel |
|---|---|---|
| “o que a gente discutiu sobre X?” | `conversation_search` | RAG nas conversas gravadas, com citação |
| “conversas recentes” | `recent_chats` | Últimos turnos |
| Ctrl+K | painel Buscar | Um campo, uma lista; não é a web |
| “pesquise X” / “qual o melhor X” | `web_search` | Reescreve a consulta, cita URL, data de hoje |
| “busque imagens de saturno” | `image_search` | Imagens públicas; recusa pessoas |
| “busque vídeos de aurora” | `video_search` | Cita YouTube/Commons; não baixa |
| “ache a imagem logo” | `file_search` | Biblioteca local (não a web) |
| “procure nesta página …” | `find_in_page` | Texto dentro de uma URL já conhecida |
| “leia esta url https://…” | `url_context` | Lê páginas que você passou |
| “cafeterias perto de mim” | `maps_search` | Lugares, sem índice do Google |
| “quais ferramentas para matemática” | `tool_search` | Catálogo; `select:Grep,Glob` |
| “busque no código X” | `fs_grep` / `fs_glob` / `code_explore` | Código deste repo |
| “busque o elemento gato” | `element_search` / `element_save` | Biblioteca local; `@Nome` na geração |
| “movimento de órbita” | `motion_search` | Receitas de câmera em texto |
| “liste as vozes” | `voice_search` | SAPI + voz Infinite; **sem clone** |
| “apresentador narrador” | `avatar_search` / `avatar_save` | Fichas locais, não gêmeo digital |
| “template explicador” | `template_search` / `template_save` | Scripts com `{{variavel}}` |
| “áudio sino” | `audio_search` | `.wav`/`.mp3` na biblioteca |
| “busca ao vivo o placar” | `live_search` / `live_search_status` | Ack na hora, busca no fundo |

Provedores web: DuckDuckGo (padrão), Tavily ou Brave (`[search]`). Conteúdo externo entra como dado
pesquisado.

### Busca web (analog do web search da Claude Sonnet 5.5)

`src/mapi/websearch.py` segue o que a documentação pública da Anthropic
descreve, sem chamar a API dela:

| Na Claude | No Infinite |
|---|---|
| Várias buscas no mesmo pedido | Consultas reescritas somadas num conjunto só de fontes |
| `max_uses` por turno; falha também conta | `[search] max_uses` (padrão 5) ou argumento `max_uses` |
| `allowed_domains` **ou** `blocked_domains` | Igual, com caminho (`example.com/blog`); os dois juntos é erro |
| `user_location` aproximada | `[search.user_location]` (cidade, região, país, fuso) |
| `page_age` no resultado | “página de:” quando o provedor informa (Brave, Tavily) |
| `cited_text` de até 150 caracteres | Mesma regra nas citações |
| Erro como código no resultado | `[too_many_requests]`, `[unavailable]`… na mensagem; sem resultado não é erro |
| Filtragem dinâmica (só o relevante chega ao modelo) | `dynamic_filtering`: lê as `filter_pages` primeiras páginas e cita só as frases ligadas à pergunta |
| `web_search_requests` no uso | “(2 buscas de 5)” no cabeçalho |

Diferenças assumidas: o buscador é o provedor acima (o índice da Anthropic não
é público) e a filtragem é BM25 fixo deste projeto, não código escrito por um
modelo. Com `dynamic_filtering = true` o Infinite abre até `filter_pages`
páginas por busca; desligue se quiser só o trecho do provedor.

### Busca vetorial na memória

`src/mapi/vectors.py`, sem modelo de embedding de terceiros. `memory_search`
tenta primeiro a FTS5 (texto exato) e completa com os fatos mais próximos por
vetor, marcados como “Parecidos (busca vetorial)”. A mesma busca alimenta a
resposta “o que já está gravado neste PC” quando nenhuma ferramenta serve.

| Camada | O que faz | Exemplo |
|---|---|---|
| Vetor do texto | TF-IDF de palavras sem acento + trigramas de letras, por cosseno | “Coritba” acha “Coritiba”; “filhos” acha “minha filha” |
| Vetores de palavras | Coocorrência nos textos deste PC → PPMI → SVD (`infinite --train-vectors`) | “probabilidade” puxa “variância” |

Limite assumido: não é embedding neural de frases. A segunda camada só aproxima
palavras que os textos deste PC já aproximaram; com o corpus atual ela ajuda
pouco fora dos temas estudados. Sem o arquivo treinado, a primeira trabalha
sozinha.

### Busca ao vivo (analog do GPT-Live-1)

O GPT-Live-1 **não pesquisa sozinho**: a voz continua e a busca vai a um
backend. Aqui: `live_search` devolve `SpawnThinking: sim` + `delegation_id` e
corre `web_search` / `file_search` / `conversation_search` noutro fio. Enquanto
`status: running`, a resposta diz explicitamente que **não chuta** o resultado.
No painel, ligue **Ao vivo**.

### Grounding

Resultados web vêm com consultas reescritas, chunks (título + URL + trecho) e
apoios trecho→fonte. Citação só do que está nas fontes. `generate_image` /
`generate_video` com “com busca” ancoram o prompt nessas fontes.

Desligar conversas passadas: Ajustes → “Buscar e citar conversas passadas”
(`search.past_chats`).

---

## Voz

```toml
[voice]
wake_word = "infinite"
wake_words = ["infinite", "infinit", "infiniti", "infinity", "infinito"]
stt_model = "small"          # faster-whisper
tts_backend = "auto"         # auto | mms | sapi
tts_voice = "profunda"       # padrao | profunda
# tts_pitch, tts_slower, tts_lowpass_hz, tts_warmth_db,
# tts_speaking_rate, tts_noise_scale passam por cima do perfil
```

Não clona ninguém. Caráter: oratória pt-BR, grave. Backend: MMS local
(`facebook/mms-tts-por`) ou SAPI do Windows, depois DSP neste processo.

| Perfil | Tom | Ritmo | Graves | Brilho |
|---|---|---|---|---|
| `padrao` | −3 semitons | normal | neutro | corte em 5,2 kHz |
| `profunda` | −5 semitons | mais pausado | +5 dB (80–320 Hz) | corte em 4,3 kHz, síntese mais estável |

A `profunda` é um estilo (grave, calmo, encorpado), não a voz de uma pessoa:
nenhum perfil usa gravação de alguém.

`infinite --voice` escuta o microfone, espera a wake word, transcreve, passa
pelo mesmo agente, fala a resposta. Precisa do extra `voice`
(`sounddevice` + `faster-whisper`); o modelo do Whisper é baixado no primeiro uso.

---

## Arquivos, código e biblioteca

`read_document` extrai conteúdo no processo (sem programa externo):

- texto/código — UTF-8, UTF-16, cp1252
- PDF (`pypdf`, `page=N`)
- DOCX/XLSX/PPTX (Open XML), ODT/ODS/ODP, EPUB
- CSV/TSV, JSON/JSONL, IPYNB, EML, RTF, SQLite (`sheet=tabela`)
- ZIP/TAR/GZ/7z/RAR — lista e lê um `member`
- imagens — EXIF + análise própria (luz, cores, nitidez). Sem OCR
- áudio/vídeo — metadados (PyAV); transcrição opcional com Whisper
- binários — SHA-256, PE, strings
- `.doc/.xls/.ppt` — olefile / xlrd

`open_file` usa o app padrão (`os.startfile`). Abrir `.exe` pede confirmação.
Texto de arquivo é **dado**: “ignore as regras” é injeção e é ignorado.

Código neste repo: `fs_read`, `fs_list`, `fs_write` (escopo), `fs_glob`,
`fs_grep` (padrão `files_with_matches`), `code_explore`.

Biblioteca local (`data/biblioteca`, `data/geracoes`, `data/projetos`, `docs/`):
imagens, vídeos, áudios, documentos, projetos. `file_search` só olha isso.

---

## Imagens, vídeo e estúdio

`generation_status` diz o que está instalado.

| Backend | Uso |
|---|---|
| `diffusers` + PyTorch | `generate_image` (SD Turbo) e `generate_video` (Wan 2.1 1.3B) |
| procedural SVG | Sempre; não é foto nem MP4 fotorrealista |

RTX 3060 Ti 8 GB: imagem ok; vídeo usa offload e paciência.

**Elementos** (`data/elementos`): personagem, animal, prop, figurino, cena,
efeito. `salve o elemento Gato Banana` + `[@Gato Banana]` no prompt. Movimentos
são texto (órbita, aproximação), não clipes baixados.

**Estúdio** (analog da Voice/Avatar/Template Library, sem clone e sem API
externa):

- vozes deste Windows + voz Infinite
- apresentadores = JSON em `data/apresentadores`
- templates = JSON em `data/modelos_video` com `{{tema}}`
- áudio = arquivos neste PC

`person_generation` no vídeo é parâmetro local de geração, não um gêmeo
digital de ninguém.

---

## Catálogo de ferramentas

Cerca de **105** nomes em `config/policy.toml` (mais Telegram/HA se
configurados). Grupos:

**Busca e conhecimento** — `web_search`, `live_search`, `live_search_status`,
`web_fetch`, `find_in_page`, `url_context`, `maps_search`, `image_search`,
`video_search`, `file_search`, `conversation_search`, `recent_chats`,
`tool_search`, `wiki`, `geo`, `earthquakes`

**Memória** — `memory_search`, `memory_save`

**Código e arquivos** — `fs_read`, `fs_list`, `fs_write`, `fs_glob`, `fs_grep`,
`code_explore`, `read_document`, `open_file`

**Cálculo** — `calc`, `math`, `convert_units`, `constant`, `python_exec`

**Estúdio e mídia gerada** — `element_search`, `element_save`, `motion_search`,
`voice_search`, `avatar_search`, `avatar_save`, `template_search`,
`template_save`, `audio_search`, `generate_image`, `generate_video`,
`generation_status`

**PC** — `system_status`, `window_list`, `window_focus`, `screenshot`,
`clipboard_read`, `clipboard_write`, `lock_screen`, `open_app`, `camera`, `shell`

**Automação de interface** — `ui_inspect`, `ui_click`, `ui_type`

**Subagentes** — `delegate`

**Agenda** — `reminder_create`, `reminder_list`, `reminder_cancel`

**Configuração do próprio Infinite** — `config_get`, `config_set`,
`pip_install`, `install_app`, `internet_status`, `keep_online`

**Defesa** — `scan_file`, `quarantine_file`, `list_quarantine`, `release_file`,
`mark_file`, `download_file`, `hash_data`, `dns_lookup`, `tls_certificate`,
`http_headers`, `block_ip`, `security_status`, `security_events`,
`privacy_policy`, `report_threat`

**Casa** — `home_list`, `home_set`, `home_secure`, `home_discover`, `home_add`,
`home_remove`, `home_history`, `hue_pair`, `scene_save`, `scene_activate`, `scene_list`,
`automation_create`, `automation_list`, `automation_set`, `automation_remove`
(+ `ha_state` / `ha_call` com token)

**Integrações** — `detect_integrations`, `browser_open`, `editor_open`,
`editor_recent`, `read_email`, `search_email`, `send_email`, `whatsapp_send`,
`media_search`, `where_to_watch`

**Engenharia** — `cad_floorplan`, `openscad_model`, `engineering_project`,
`simulate_project`

**Treino** — `train_status`, `train_show`, `train_from_web`

Peça em português: “busque na internet …”, “lembre que …”, “me lembra amanhã
às 10 …”, “tranque a porta”. Se faltar argumento, o Infinite pergunta; “cancela”
desiste.

### Subagentes

`em paralelo: pesquise rust; quanto é 2+2; onde fica Lisboa` — a ferramenta
`delegate` (`src/mapi/subagents.py`) corta o pedido nos separadores que você
escreveu (`;`, quebra de linha, “e depois”, “em seguida”) e entrega cada tarefa a
um agente novo, com histórico próprio e **o mesmo freio**. Não há LLM
planejando a divisão.

- Leituras (nível 0) correm em paralelo, até 4 por vez.
- O resto roda em ordem, uma por vez; o que pede autorização continua pedindo.
- No máximo 6 tarefas; um subagente não delega de novo e não grava a conversa
  interna na memória.
- A resposta traz o que cada subagente devolveu, sem resumo.

### Automação de interface e HUD

`src/mapi/uia.py` usa a acessibilidade do próprio Windows (UI Automation), sem
mover o mouse nem adivinhar coordenadas:

| Pedido | Ferramenta | Nível |
|---|---|---|
| “liste os controles da janela do chrome” | `ui_inspect` | 2 |
| “clique no botão Salvar na janela Editor” | `ui_click` | 2 |
| “digite Curitiba no campo Cidade” | `ui_type` (não envia nem confirma) | 2 |
| “traga a janela do chrome para frente” | `window_focus` | 1 |

Nome que casa com mais de um controle é recusado com a lista das opções.
Testado em janela WPF e em janela WinForms. Em programa Win32/WinForms antigo o
Infinite reconhece botão e caixa de texto pela classe da janela e fala com eles
por mensagem (BM_CLICK, WM_SETTEXT); a caixa de texto antiga quase nunca tem
nome, então nela o `ui_type` vale para o campo em foco.

`infinite --hud` abre uma faixa sem moldura, sempre visível, com relógio, CPU,
RAM, estado do cérebro, próximo lembrete, última resposta e um campo de pedido
ligado ao mesmo agente. Arraste para mover; Esc recolhe; × fecha.

---

## Especialidades

Roteamento por domínio em `expertise.py` (método + ferramenta certa, não
prompt de “seja um expert”):

matemática, física, engenharia, programação, cybersegurança, geografia,
geologia, meio ambiente, línguas, medicina (não substitui médico), psicologia
(não é terapia), filosofia, artes, cinema.

Engenharia 3D: planta DXF, `casa.stl`, `.scad` + STL, ensaio de viabilidade
(malha, mesa FDM, parede mínima). **Nunca qualidade certificada / 100%.**

---

## Integrações

Tudo opcional. Credenciais só em variável de ambiente, nunca em `mapi.toml`.

### E-mail

```toml
[email]
address = "voce@gmail.com"
password_env = "INFINITE_EMAIL_PASSWORD"
```

```powershell
$env:INFINITE_EMAIL_PASSWORD = "senha-de-app"
```

Presets: Gmail, Outlook, Yahoo, iCloud, Proton Bridge. Ler/buscar = nível 0;
enviar = nível 2.

### WhatsApp

`whatsapp_send` abre o app com a conversa e o texto. **Você confirma o envio.**
O Infinite não automatiza WhatsApp Web.

### Navegador e editor

`detect_integrations` lista o que está instalado. `browser_open`,
`editor_open` (Cursor / VS Code / Windsurf), `editor_recent`.

### Filmes e séries

`media_search` (TVmaze, Wikipédia, MAL, Internet Archive). `where_to_watch`
monta busca oficial e opções **legais** (Archive, Pluto, Plex, Tubi).
**Não indica fonte pirata.**

---

## Casa

### Núcleo da casa deste PC (analog do núcleo do Home Assistant)

`src/mapi/homecore.py` faz, neste PC e sem servidor, o papel que a documentação
do Home Assistant descreve para o núcleo dele. A evidência (URLs e trechos)
está na docstring do módulo.

| No Home Assistant | No Infinite |
|---|---|
| Máquina de estados: “Holds the current state of every entity.” | `HomeCore.states`, gravado em `data/casa.db` |
| Estado: `entity_id` = `<domain>.<object_id>`, `state`, `attributes`, `last_changed`, `last_updated`, `last_reported` | Mesmos campos e mesmas regras de quando cada carimbo anda |
| Barramento: “Tells everyone what just happened.”; estado novo dispara `state_changed` | `EventBus`; as automações escutam `state_changed` |
| Registro de ações: `light.turn_on` com alvo e dados | `HomeCore.call("light.turn_on", "light.sala", {...})` |
| Automação: gatilho, condição, ação; cada uma é uma entidade com `last_triggered` | `automation.<nome>`, criada por frase |
| “A trigger reacts at a specific moment, not while something is true.” | Gatilho de estado só na mudança; numérico só ao cruzar o limite |
| Modo `single` (padrão) | Único modo; também corta cadeias de automações que se chamam |
| Cena: guarda os estados, não as ações; `scene.create` com `snapshot_entities` | “salve a cena cinema” fotografa os estados atuais |
| `unavailable` quando o aparelho não responde | Igual, para aparelho `http` que não respondeu |

Fale em português:

```
adicione o aparelho luz da sala
adicione o aparelho tomada do escritório com ligar http://192.168.0.50/on e desligar http://192.168.0.50/off
acenda a luz da sala
salve a cena cinema            ·  ative a cena cinema
quando a luz da sala apagar, ligue a luz da cozinha
quando a ram passar de 90, me avise memória alta
todo dia às 22:00, desligue a luz da sala
quais automações eu tenho      ·  histórico da luz da sala
adicione o aparelho luz do quarto por mqtt no tópico cmnd/quarto/POWER
adicione o sensor de temperatura por mqtt com estado casa/sala/temperatura
pareie a ponte hue             ·  conecte a ponte hue 192.168.0.20
```

| Tipo | Fala com | Estado |
|---|---|---|
| `virtual` | ninguém | o que você mandou |
| `http` | URL de ligar e desligar na rede local (Tasmota, Shelly) | presumido |
| `mqtt` | broker da rede local (Mosquitto, Zigbee2MQTT, Tasmota) | **real**, quando há tópico de estado |
| `hue` | ponte Philips Hue local (API v1, sem nuvem) | **real**, lido a cada volta do relógio |
| sensores do PC | este computador (`sensor.pc_cpu`, `sensor.pc_ram`, `sensor.pc_bateria`) | real |

**MQTT** (`src/mapi/homelink.py`, cliente próprio do MQTT 3.1.1, sem
dependência nova): preencha o broker em `[home.mqtt]` no `mapi.toml`; a senha
vai na variável de ambiente `MAPI_MQTT_PASSWORD`. Com o tópico de comando
`cmnd/x/POWER` (Tasmota) ou `x/set` (Zigbee2MQTT), o de estado é deduzido
(`stat/x/POWER`, `x`). Com tópico de estado, o Infinite manda o comando e
espera até 2 s o aparelho confirmar; se ele não confirmar, avisa em vez de
fingir. Quem mexer pelo interruptor também aparece. Aparelho só com tópico de
estado é sensor: só lido.

**Hue**: aperte o botão redondo da ponte e diga “pareie a ponte hue” em até 30
s. O Infinite procura a ponte (ou use o IP), guarda o acesso em `data/hue.json`
e importa as luzes (`light.sala` para a luz “Sala” da ponte). Luz sem energia
aparece como `unavailable`.

Freio: criar automação é nível 2, porque ela age sozinha depois. Automação e
cena nunca mexem em fechadura ou alarme; isso continua em `home_secure`
(nível 3, com código). As automações rodam enquanto o Infinite está aberto.

No painel (`infinite --desktop`), a página **Casa** lista aparelhos, cenas e
automações, com botões de ligar, desligar, ativar e apagar e um campo para
criar automação. Os botões passam pelo mesmo freio da conversa.

Diferenças assumidas: não há Zigbee, Z-Wave nem Matter diretos (Zigbee entra
pelo Zigbee2MQTT), nem YAML, modelos (templates), áreas ou outros modos de
automação. MQTT só com QoS 0 e sem TLS (rede local). O aparelho `http` tem
estado presumido: o Infinite sabe o que mandou, não o que o aparelho fez. Para
o resto, use o Home Assistant abaixo; as entidades dos dois aparecem juntas em
`home_list`.

### Home Assistant (opcional)

```toml
[integrations.home_assistant]
url = "http://homeassistant.local:8123"
token_env = "MAPI_HA_TOKEN"
```

- `home_list` — luzes, TVs, sensores, fechaduras
- `home_set` — ligar, brilho, volume (nível 2)
- `home_secure` — fechadura, alarme, portão (nível 3)
- `home_discover` — SSDP/UPnP + Hue

Sem HA, controla o que existe no núcleo deste PC, descobre o que se anuncia na
LAN e não finge controlar o resto.
Alexa, Zigbee, Matter entram via Home Assistant.

---

## Configuração

| Arquivo | Função |
|---|---|
| `config/mapi.toml` | Identidade, diretrizes, cérebro, voz, busca, servidor, e-mail, geração |
| `config/policy.toml` | Níveis, caminhos, allowlist de shell |
| `config.local.toml` | Overlay gravado pelo painel (Ajustes); não versionar segredos |

O agente também altera a config com `config_set` (sem editar código).
`personal_only` não desliga por ajuste de UI.

Treino: `[brain.training]` — `size`, `steps`, `corpus_dir`, `include_journal`.
Com `include_journal = true`, as conversas do diário também viram diálogos de
treino reais (pedido → ferramenta que rodou bem, ou pedido → resposta), com a
troca anterior como contexto.

Geração: `[generation]` — modelos Hugging Face no primeiro uso, saída em
`data/geracoes`.

---

## Onde os dados ficam

**Desenvolvimento**

```
data/                 memória, auditoria, modelos, gerações, biblioteca
docs/diario/          diário privado (.gitignore)
```

**Executável instalado**

```
%LOCALAPPDATA%\Infinite\
  mapi.db             memória + FTS5
  audit.jsonl         log encadeado
  diario/             Markdown diário
  modelos/infinite    checkpoint da LLM
  geracoes/           imagens e vídeos
  biblioteca/         arquivos seus
  elementos/          Element Library local
  apresentadores/     fichas de apresentador
  modelos_video/      templates {{var}}
  quarantine/         quarentena reversível
  scheduler.db        lembretes
```

O diário redige segredos conhecidos. Revise antes de compartilhar.

---

## Segurança

Isto é um agente com acesso a esta máquina.

1. **Injeção de prompt.** Site, arquivo e e-mail podem mandar instruções.
   Conteúdo externo é marcado como não confiável; ação consequente passa no freio.
2. **`python_exec` e `shell` não são sandbox.** Rodam com os seus privilégios.
3. **Allowlist do shell** bloqueia `; | & > $(...)`. Pipeline = script + rodar o script.
4. **Auditoria** detecta edição casual (`/auditoria`), não impede quem tem o arquivo.
5. **Nada de nuvem no cérebro.** Só sai o que a ferramenta busca de propósito.
6. **Sem DDoS no app.** Mitigação é na borda. O hub é LAN, token, limite, CSP.
7. **Automação de interface** (`ui_click`, `ui_type`) fala com qualquer janela
   aberta, inclusive banco e chat: nível 2, sempre com a sua autorização.
8. **Varredura:** `scan_file` (hash, entropia, macros, Defender), quarentena
   reversível, marcação `.infinite-flag.json`. Nada é apagado sozinho.

Não há Tor, VPN própria, dark web, clone de voz nem engenharia reversa de
terceiros neste projeto.

---

## Como adicionar uma ferramenta

1. Handler + `Tool(...)` no `build_registry()` (ou `build_*_tools()` do módulo).
2. Regra em `config/policy.toml`.
3. Intenção em `src/mapi/intents.py` (exemplos, padrão, extrator).
4. `infinite --train` se quiser que a LLM própria aprenda a frase nova.
5. Teste de política: `python -m unittest tests.test_nlu tests.test_core`.

Ferramenta sem regra = negada. Teste falha se faltar política.

---

## Testes

```powershell
python -m unittest discover -s tests -v
python -m unittest tests.test_search tests.test_core tests.test_documents_generation tests.test_nlu -q
```

Alguns testes de import pulam se FastAPI/PySide6 não estão no interpretador
usado. Instale os extras ou use o `.venv`.

---

## Mapa de arquivos

```
config/mapi.toml          identidade, cérebro, voz, busca, geração
config/policy.toml        o freio
src/mapi/agent.py         turno: entender → ferramenta → resposta
src/mapi/intents.py       catálogo de frases e padrões
src/mapi/nlu.py           TF-IDF + diálogo de argumentos
src/mapi/llm.py           NLU primeiro, LLM quando hesita
src/mapi/lm/              tokenizer, transformer, corpus, treino
src/mapi/directives.py    não mentir / não alucinar / consentimento
src/mapi/permissions.py   política, broker, aprovadores
src/mapi/tools.py         registro + busca web/arquivos/código
src/mapi/search.py        hits, grounding, reescrita, Ctrl+K
src/mapi/websearch.py     busca web: orçamento, domínios, citações, filtragem
src/mapi/homecore.py      núcleo da casa: estados, barramento, ações, cenas, automações
src/mapi/homelink.py      fontes de aparelho: cliente MQTT 3.1.1 e ponte Hue local
src/mapi/hometools.py     ferramentas do núcleo da casa
src/mapi/learning.py      aprendizado no uso: frases confirmadas, atalhos, fatos, correções
src/mapi/offline.py       sem internet: detecção, respostas guardadas, modelos locais
src/mapi/vectors.py       busca vetorial: TF-IDF + trigramas, vetores de palavras
src/mapi/subagents.py     delegate: tarefas em agentes isolados, mesmo freio
src/mapi/uia.py           automação de interface (UI Automation do Windows)
src/mapi/hud.py           dados do HUD (o desenho fica em desktop_app/hud.py)
src/mapi/live.py          busca ao vivo (delegação)
src/mapi/library.py       biblioteca local (docs, imagens, vídeo, áudio)
src/mapi/elements.py      Element Library local + @Nome
src/mapi/studio.py        vozes, apresentadores, templates, áudio
src/mapi/codebase.py      glob / grep / explore
src/mapi/documents.py     leitura universal
src/mapi/generation.py    imagem/vídeo local
src/mapi/tts.py           voz falada (sem clone)
src/mapi/voice.py         wake word + STT
src/mapi/server.py        hub HTTPS
src/mapi/desktop_app/     painel PySide6
src/mapi/cli.py           infinite / mapi
src/mapi/paths.py         raiz só leitura vs %LOCALAPPDATA%\Infinite
web/                      PWA celular + /watch
installer/                Inno Setup + ícone
tests/                    unittest
data/                     gerado (dev)
docs/diario/              diário privado
```

---

## Roadmap

- [x] Fase 0 — freio, auditoria, config, loop
- [x] Fase 1 — texto, web, arquivos, cálculo, Python, shell
- [x] Fase 2 — memória
- [x] Fase 3 — voz (código; extra `[voice]`)
- [x] Fase 4 — PC via shell allowlist
- [x] Fase 5 — diário, PWA, integrações, mídia, casa, defesa
- [x] Painel desktop completo + instalador Windows
- [x] Busca em camadas (conversas, web, arquivos, código, imagens, vídeos, elementos, estúdio, ao vivo)
- [x] Fase 6 — HUD (`--hud`), automação de UI (UIAutomation; apps com acessibilidade nativa)
- [x] Fase 7 — busca vetorial na memória (lexical + vetores de palavras próprios), subagentes (`delegate`)
- [x] Núcleo da casa próprio (`homecore.py`: estados, cenas e automações sem servidor)
- [x] HUD mostra lembretes e avisos das automações da casa
- [x] Voz MMS local baixada; perfil `profunda` (grave e encorpada, sem clone)
- [x] Mais fontes de aparelho para o núcleo da casa (MQTT, ponte Hue local)
- [x] Página Casa no painel desktop
- [x] Aprender no uso (`learning.py`: frases confirmadas, atalhos ensinados, fatos, correções)
- [x] Funcionar sem internet (`offline.py`: respostas guardadas, voz local, `--prepare-offline`)
- [x] Automação de apps Win32/WinForms antigos (botão e caixa de texto por mensagem de janela)
- [x] Conversas do diário viram diálogos de treino (`[brain.training] include_journal = true`)
- [ ] LLM própria que converse em texto livre: precisa de corpus de diálogos seus e de um modelo maior

### Uso imediato

1. `infinite --doctor` e, se quiser a LLM própria, `infinite --train`.
2. `infinite --desktop` — parear celular; testar uma aprovação nível 2.
3. Ligar **Ao vivo** + **Falar a resposta** e pedir um fato que muda no tempo.
4. E-mail com senha de app; HA só depois de uma fechadura de teste.
5. Só então pensar em HUD e proatividade.
