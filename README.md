# CYBER LAB 3D + CYBER AI

Simulador educativo de cibersegurança em que a IA constrói um mundo virtual fictício e funciona como o próprio terminal desse mundo.

## Conceito principal

- O jogador escolhe a dificuldade, o tipo de ambiente e a missão.
- O AI World Builder gera uma especificação original com máquinas, endereços privados, serviços, portas, utilizadores, processos, sistema de ficheiros, salas e objectivos.
- O backend valida a especificação e guarda o mundo e o estado em SQLite.
- O renderer Three.js constrói a apresentação 3D a partir das máquinas, serviços e salas gerados.
- O jogador escreve comandos no terminal. A IA interpreta-os usando o estado real do mundo e responde em formato de terminal.
- As operações propostas pela IA são validadas pelo motor virtual antes de serem persistidas.
- O painel 3D, as salas, os serviços, o terminal e a missão são sincronizados com o mesmo mundo.

**A IA é o terminal e a representação do servidor virtual. Não existe uma shell real por trás do jogo.**

## Arquitectura

- `server.py`: servidor HTTP, fornecedor OpenAI-compatible, AI World Builder e endpoint do terminal IA.
- `world_engine.py`: validação da especificação, normalização de salas e persistência SQLite.
- `terminal_engine.py`: sistema de ficheiros virtual, permissões e validação de operações.
- `index.html`: interface 3D, configuração inicial, renderer de salas geradas e terminal ligado à API.
- `tests/`: testes do mundo, persistência, permissões, descobertas e desbloqueio por evidência.
- `.github/workflows/python-checks.yml`: compilação e testes Python automáticos.

## Requisitos

- Python 3.10 ou superior.
- Uma chave de API de um fornecedor compatível com OpenAI Chat Completions.
- Ligação à Internet para a API de IA e para carregar Three.js através de CDN.
- Navegador moderno com WebGL.

## Instalação no Termux

```bash
pkg update
pkg install python git -y
git clone -b ai-world-engine-v1 https://github.com/josembachi/-novo-reposit-rio-no-GitHub.-Nome-cyber-lab-3d-ai.git
cd -- -novo-reposit-rio-no-GitHub.-Nome-cyber-lab-3d-ai
cp .env.example .env
nano .env
python server.py
```

Depois abre no navegador:

`http://127.0.0.1:8080`

No Kali Linux, os mesmos comandos funcionam depois de instalar Python e Git.

## Configuração da IA

Edita o ficheiro `.env`:

```env
AI_API_KEY=A_TUA_CHAVE
AI_BASE_URL=https://openrouter.ai/api/v1
AI_MODEL=openai/gpt-4o-mini
CYBER_HOST=127.0.0.1
CYBER_PORT=8080
```

A chave fica apenas no servidor. Nunca a coloques no HTML nem no GitHub.

Sem uma chave válida, a aplicação não consegue pedir à IA que construa um mundo nem interpretar comandos. O endpoint `/api/health` indica se existe uma chave configurada, não garante que o fornecedor a aceite ou que tenha saldo.

## Como jogar

1. Abre a aplicação e escolhe dificuldade e tipo de ambiente.
2. Escreve uma missão ou deixa a IA escolher.
3. Carrega em **CRIAR MUNDO COM IA**.
4. Espera pela geração e validação do mundo.
5. Explora o cenário 3D e usa o terminal para investigar o mundo.
6. Comandos como `nmap`, `ls`, `cat`, `find`, `grep`, `ps`, `ss`, `mkdir`, `touch`, `cd`, `chmod`, `open` e `unlock` são interpretados pela IA com base nos recursos virtuais existentes.

O motor valida operações como criação e escrita de ficheiros, mudança de directório, descobertas de serviços, abertura de salas e desbloqueio de serviços através de códigos existentes em ficheiros legíveis.

## API

- `GET /api/health`: estado da configuração da IA.
- `POST /api/world/create`: gera e guarda um mundo.
- `GET /api/world?world_id=...`: consulta mundo e estado.
- `GET /api/world/list`: lista mundos guardados.
- `POST /api/world/terminal`: envia um comando ao terminal IA.

## Segurança

- Os endereços IP e os alvos pertencem exclusivamente ao mundo fictício.
- Não se usa `subprocess`, shell, Docker, PRoot nem comandos do sistema anfitrião.
- O terminal só pode alterar o estado através das operações permitidas e validadas pelo backend.
- O desbloqueio de um serviço exige que o código exista num ficheiro virtual legível pelo utilizador.
- A chave de API permanece no servidor e a base de dados `data/cyberlab.db` não deve ser publicada.

## Testes

Executa:

```bash
python -m compileall -q server.py world_engine.py terminal_engine.py
python -m unittest discover -s tests -v
```

O workflow GitHub Actions executa estes mesmos controlos em pushes e pull requests.
