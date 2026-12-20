# CYBER LAB 3D + CYBER AI

Laboratório educativo de cibersegurança com exploração 3D, terminal fictício, missões e uma IA que acompanha o estado real do jogo.

## Arquitectura em evolução

O desenvolvimento está a migrar para uma arquitectura em que a IA constrói e conhece o mundo virtual, enquanto o jogador controla o servidor através do terminal. A IA representa o terminal e o servidor virtual; não é uma shell real e não executa comandos no dispositivo.

### Novo motor de mundo (branch \`ai-world-engine-v1\`)

- \`world_engine.py\`: validação da especificação do mundo, ambiente fictício inicial e persistência SQLite.
- \`POST /api/world/create\`: pede ao modelo de IA para construir um mundo a partir de preferências e guarda-o após validação.
- \`GET /api/world\`: devolve o mundo e o estado persistente; aceita \`?world_id=...\`.
- \`GET /api/world/list\`: lista os mundos guardados.
- Base de dados: \`data/cyberlab.db\` (criada automaticamente; não deve ser publicada).

Exemplo de criação:

\`\`\`bash
curl -X POST http://127.0.0.1:8080/api/world/create \
  -H 'Content-Type: application/json' \
  -d '{"preferences":{"difficulty":"intermediate","environment":"datacenter","description":"Um servidor Web com uma base de dados protegida"}}'
\`\`\`

A criação por IA exige \`AI_API_KEY\` configurada. O mundo só é guardado depois de passar pela validação estrutural. A integração do endpoint de terminal com a interface e a sincronização dinâmica do renderer 3D ainda estão pendentes. O endpoint já existe no backend, mas a interface actual ainda não o utiliza.

## Funcionalidades iniciais

- Corredor 3D em primeira pessoa com Three.js.
- Portas e serviços fictícios: SSH (22), HTTP (80), HTTPS (443) e MySQL (3306).
- Missões, XP, flags, radar e controlos móveis.
- CYBER AI contextual: recebe missão, posição do jogador, portas, salas, flags e comandos recentes.
- Backend Python sem dependências externas, compatível com APIs OpenAI Chat Completions.
- Chave de API guardada apenas no servidor, em `.env`.

## Executar no Termux

```bash
pkg install python -y
cp .env.example .env
nano .env
python server.py
```

Abre http://127.0.0.1:8080 no navegador.

Para alterar a porta sem editar código: `CYBER_PORT=8081 python server.py`.

## Activar a IA

Edita `.env` e configura:

```env
AI_API_KEY=A_TUA_CHAVE
AI_BASE_URL=https://openrouter.ai/api/v1
AI_MODEL=openai/gpt-4o-mini
CYBER_HOST=127.0.0.1
CYBER_PORT=8080
```

O jogo funciona sem chave em modo local. O endpoint `/api/health` indica se existe uma chave configurada, não se ela tem saldo ou está válida.

## Segurança

- O alvo 10.10.10.5 é fictício e existe apenas dentro do jogo.
- Os comandos do terminal são simulados no navegador e nunca são enviados para uma shell.
- A IA só pode propor acções de jogo permitidas; o backend valida cada acção contra o estado recebido.
- A IA não pode desbloquear a porta 3306. O jogador tem de encontrar e introduzir o código da missão.
- Nunca coloques chaves de API no HTML ou no GitHub.

## Testes automáticos

O projecto inclui testes unitários em `tests/` e um workflow GitHub Actions em `.github/workflows/python-checks.yml`. Para executar localmente:

```bash
python -m compileall -q server.py world_engine.py terminal_engine.py
python -m unittest discover -s tests -v
```

## Ficheiros

- `index.html`: jogo 3D e integração CYBER AI.
- `server.py`: servidor local, API da IA e endpoints do mundo virtual.
- `world_engine.py`: validação e persistência do mundo virtual.
- `terminal_engine.py`: validação das operações do terminal virtual.
- `tests/`: testes do motor do mundo e operações virtuais.
- `.env.example`: configuração de exemplo sem segredos.
- `.gitignore`: ignora segredos e ficheiros temporários.
