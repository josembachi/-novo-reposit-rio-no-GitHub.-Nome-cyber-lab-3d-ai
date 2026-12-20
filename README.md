# CYBER LAB 3D + CYBER AI

Simulador educativo de cibersegurança com um mundo 3D fictício, um servidor virtual persistente e um terminal Linux simulado.

## Conceito

- O AI World Builder cria mundos de treino com máquinas, IPs privados, serviços, portas, utilizadores, processos, ficheiros, salas e missões.
- O mundo é validado e guardado em SQLite.
- O renderer 3D apresenta as salas e os serviços desse mesmo mundo.
- O jogador interage com o mundo através de um terminal virtual.
- O botão **HELP** analisa a missão, o estado do laboratório e os erros recentes, dando pistas sem executar comandos pelo jogador.

## Como funciona o terminal

O terminal principal utiliza a CYBER AI através de `call_virtual_terminal()` em `server.py`. A IA interpreta cada comando, propõe saída e operações estruturadas; `terminal_engine.py` valida e aplica essas operações exclusivamente ao mundo virtual, que é persistido em SQLite. `virtual_shell.py` é um interpretador determinístico legado, mantido para compatibilidade e testes, mas não é o executor do endpoint principal `/api/world/terminal`.

O motor valida:
- Maiúsculas/minúsculas nos nomes dos comandos (`ls` funciona; `LS` não é o mesmo executável).
- Sintaxe básica, argumentos, comandos inexistentes e códigos de saída.
- Sistema de ficheiros virtual, directórios, permissões e operações de leitura/escrita.
- Pipes (`|`), redireccionamentos (`>`, `>>`, `<`), sequência (`;`) e condições (`&&`, `||`).
- Estado de processos, serviços, portas e máquinas do mundo virtual.

### Ambiente Linux virtual inicial

O AI World Builder cria a hierarquia inicial, utilizadores, ficheiros de configuração, ferramentas e processos para cada mundo. A raiz `/` é um invariante estrutural: se a IA a omitir, o validador acrescenta apenas essa entrada mínima. O World Builder tem de criar a home de `operator` e todos os directórios-pai; caminhos duplicados, permissões inválidas e pais inexistentes são rejeitados. Se a primeira geração falhar na validação ou vier truncada, o servidor faz uma segunda tentativa de correcção antes de devolver erro. A CYBER AI do terminal pode continuar a criar, alterar e remover elementos, e todas as decisões aceites ficam guardadas no estado persistente.

### Terminal generativo

A CYBER AI interpreta qualquer comando Linux que o jogador introduza. Decide, com base no sistema virtual que ela própria construiu, se o programa existe e qual seria o resultado. Quando inventa um elemento plausível ainda não definido, tem de o materializar em operações estruturadas para que continue a existir nos comandos seguintes. O histórico e as notas de memória são enviados novamente à IA em cada pedido. A missão nunca limita os comandos.

As operações são validadas pelo servidor e nunca são executadas no Android/Kali anfitrião. Sem `AI_API_KEY`, o terminal generativo não funciona e apresenta um erro explícito, em vez de fingir que executou comandos.

### Compatibilidade legada

- Ficheiros: `ls`, `cat`, `touch`, `mkdir`, `rm`, `rmdir`, `cd`, `chmod`, `head`, `tail`, `wc`, `grep`, `find`, `stat`, `file`.
- Sistema: `pwd`, `whoami`, `id`, `hostname`, `uname`, `ps`, `history`, `which`, `env`, `date`, `df`, `du`.
- Rede: `ip`, `ifconfig`, `ping`, `nmap`, `ss`, `netstat`.
- Outros: `echo`, `printf`, `true`, `false`, `clear`, `help`, `man`, `sudo`, `sleep`, `open`, `unlock`, `tree`, `groups`, `free`, `mount`.

**Limite actual:** o terminal principal é interpretado por um modelo de IA e não equivale a uma implementação integral de Bash nem a um kernel Linux. A qualidade e a consistência dependem do modelo, do contexto e das operações estruturadas suportadas pelo servidor. `virtual_shell.py` implementa apenas um subconjunto determinístico para compatibilidade/testes. Nenhum destes caminhos executa comandos no sistema anfitrião.

## Arquitectura

- `server.py`: API HTTP, AI World Builder, persistência e integração do terminal/HELP.
- `world_engine.py`: validação do mundo e armazenamento SQLite.
- `terminal_engine.py`: validação de operações do mundo e regras de estado.
- `virtual_shell.py`: interpretador determinístico legado, mantido para compatibilidade e testes; não é chamado pelo terminal principal.
- `index.html`: interface 3D, controlos, terminal e painel HELP.
- `tests/`: testes unitários da persistência, mundo, permissões e terminal.
- `.github/workflows/python-checks.yml`: compilação Python, verificação de sintaxe JavaScript e testes automáticos.

## Requisitos

- Python 3.10 ou superior.
- Git.
- Navegador moderno com WebGL.
- Chave de API compatível com OpenAI Chat Completions para criar mundos com IA e usar o HELP contextual.
- Internet para contactar o fornecedor de IA e carregar Three.js através de CDN.

Cada comando do terminal é interpretado pela CYBER AI e requer uma chave API e ligação ao fornecedor configurado.

## Instalação no Termux

```bash
pkg update
pkg install python git -y
git clone --branch ai-world-engine-v1 https://github.com/josembachi/-novo-reposit-rio-no-GitHub.-Nome-cyber-lab-3d-ai.git cyber-lab-3d-ai
cd cyber-lab-3d-ai
cp .env.example .env
nano .env
python server.py
```

Depois abre no navegador:

`http://127.0.0.1:8080`

No Kali Linux, instala Python e Git e executa os mesmos comandos.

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

A chave é necessária para gerar mundos, interpretar comandos do terminal e pedir ajuda contextual. O endpoint `/api/health` informa se existe uma chave configurada, mas não garante que o fornecedor a aceite ou que exista saldo.

## Como jogar

1. Abre a aplicação.
2. Escolhe a dificuldade, o ambiente e a missão.
3. Carrega em **CRIAR MUNDO COM IA**.
4. Espera que o mundo seja gerado e validado.
5. Explora o cenário e usa o terminal para investigar.
6. Quando ficares bloqueado, carrega em **HELP**. A IA analisa o contexto e sugere uma pista. Não executa o comando por ti.

Exemplos para experimentar:
```bash
pwd
ls -la
ping -c 2 10.10.10.5
nmap -sV 10.10.10.5
mkdir investigacao && cd investigacao
echo "primeira nota" > notas.txt
cat notas.txt
cat notas.txt | grep nota
```

## API

- `GET /api/health`: estado da configuração da IA.
- `POST /api/world/create`: cria e guarda um mundo.
- `GET /api/world?world_id=...`: consulta mundo e estado.
- `GET /api/world/list`: lista mundos guardados.
- `POST /api/world/terminal`: envia o comando à CYBER AI, valida as operações e persiste o resultado.
- `POST /api/world/help`: pede ajuda contextual sem executar comandos.

## Segurança

- Não utiliza `subprocess`, `shell=True`, PRoot, Docker nem executáveis do sistema anfitrião.
- Todos os ficheiros, caminhos, processos, endereços IP e portas são virtuais.
- A base de dados `data/cyberlab.db` guarda o progresso local e não deve ser publicada.
- A chave de API permanece no servidor e não deve ser publicada.

## Testes

```bash
python -m compileall -q server.py world_engine.py terminal_engine.py virtual_shell.py
python -m unittest discover -s tests -v
```

O GitHub Actions executa também `node --check` no JavaScript da interface. A experiência 3D deve ainda ser testada manualmente num navegador de computador e telemóvel.


## Continuidade do terminal e fiabilidade dos pedidos

- Cada comando é executado contra o mundo e o estado persistidos em SQLite; o histórico conserva até 200 comandos, respectivas saídas, códigos de saída e timestamps.
- Os pedidos de terminal do mesmo mundo são serializados para impedir colisões entre comandos enviados quase ao mesmo tempo.
- O contexto enviado à IA é limitado de forma estrutural: conteúdos longos, histórico e notas antigas são reduzidos sem cortar JSON a meio. O contexto assinala explicitamente quando partes do filesystem, histórico ou memória foram omitidas.
- Uma resposta do World Builder que falhe a validação ou seja truncada recebe uma tentativa adicional de correcção antes de o servidor devolver erro.
- A criação de mundos pode demorar até cerca de 260 segundos no navegador; os comandos do terminal têm um limite de espera de 70 segundos na interface e 60 segundos no pedido ao fornecedor de IA.
- Uma excepção interna do interpretador é convertida numa mensagem de erro de terminal e o histórico é guardado, em vez de deixar o pedido sem resposta.
- A interface distingue a execução do comando da actualização do painel 3D. Se o comando já foi executado e a actualização visual falhar, isso é apresentado como aviso separado.
- A interface tem um limite de espera de 20 segundos e apresenta explicitamente o timeout, em vez de permanecer indefinidamente em «A PROCESSAR».
- Comandos sem stdout mostram uma confirmação visual discreta com o código de saída.

**Limitação importante:** esta versão continua a usar um interpretador Linux virtual, não um kernel Linux completo nem uma distribuição Kali/Ubuntu integral. Comandos que ainda não estejam implementados não passam magicamente a existir; devolvem o erro normal de comando não encontrado. A execução de qualquer ferramenta nova deve ser adicionada ao ambiente virtual e coberta por testes, sem executar comandos no Android ou no sistema anfitrião.
