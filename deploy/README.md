# Infinite na nuvem

O cérebro roda nesta VM. Celular, painel do PC e relógio (PWA + push) são clientes. O Windows da casa, se quiser controlar janelas/WhatsApp, liga com:

```text
infinite --companion --url wss://SEU_DOMINIO --token TOKEN_DO_PAREAMENTO
```

## O que você precisa

- VM Linux **sempre ligada**, disco persistente, IP público
- Domínio apontando para essa VM
- GPU NVIDIA se for treinar a LLM ou gerar imagem/vídeo (senão o NLU responde sozinho)

Hospedagem compartilhada da Hostinger não serve. GPU por hora sem disco também não: acaba o crédito, some o volume.

## Subir

```bash
cd deploy
cp .env.example .env   # edite INFINITE_DOMAIN
docker compose up -d --build
```

O compose imprime o código de pareamento nos logs:

```bash
docker compose logs -f infinite
```

Abra `https://SEU_DOMINIO`, digite o código. O painel desktop (conexão → nuvem) usa a mesma URL e o token.

Treino na mesma VM:

```bash
docker compose exec infinite infinite --train
```

## Sem GPU no Docker

Se o `gpus: all` falhar, apague essa linha no `docker-compose.yml`. Conversa, memória, web, e-mail e Python continuam.
