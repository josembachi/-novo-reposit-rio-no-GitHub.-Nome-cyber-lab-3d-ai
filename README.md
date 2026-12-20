# CYBER LAB 3D + CYBER AI

Laboratório educativo de cibersegurança com exploração 3D, terminal fictício, missões e uma IA que acompanha o estado real do jogo.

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

## Ficheiros

- `index.html`: jogo 3D e integração CYBER AI.
- `server.py`: servidor local e API da IA.
- `.env.example`: configuração de exemplo sem segredos.
- `.gitignore`: ignora segredos e ficheiros temporários.
