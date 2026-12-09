# 04 · O agente em LangGraph e a API

## O grafo

```
prepare → classify → generate → validate → [approval] → execute → answer → finish
             │           ▲          │                        │
             │           └──── repair (erro volta como feedback, máx. 3 tentativas) ──┘
             └→ finish (ambígua: pergunta de volta · proibida: recusa · conversa: responde)
```

| Nó | O que faz | Quem decide |
|---|---|---|
| prepare | procura injeção e mascara dado pessoal **antes** de qualquer LLM | código |
| classify | dado / ambígua / proibida / conversa; reescreve a pergunta de seguimento ("e em outubro?") para ficar completa | gpt-4o-mini |
| generate | escreve o SQL com o dicionário inteiro + regras + few-shot (treino + memória validada) | gpt-4.1-mini |
| validate | guard do SQL (AST + EXPLAIN); SQL inválido volta para corrigir; caro vai para aprovação | código |
| approval | `interrupt()`: o grafo **para**, o checkpointer guarda o estado; volta com `Command(resume=...)` | pessoa |
| execute | roda com o papel só de leitura; erro ou vazio volta para corrigir | Postgres |
| answer | o modelo escreve a frase; o código confere cada número contra o resultado | modelo + código |

Cada efeito externo (LLM, banco, guard) é uma função em `Deps`, então os testes rodam o grafo inteiro sem LLM e
sem banco (`tests/test_agent.py`: ambígua, proibida, injeção, reparo, recusa do guard, aprovação aceita e negada,
número inventado, pergunta de seguimento, memória).

## Checkpointer × Store (memória curta × memória longa)

- **Checkpointer** (`SqliteSaver`, uma thread por conversa = um chat do Telegram): guarda o estado do grafo a cada
  passo. É o que permite "e em outubro?" (o histórico está lá) e é o que permite a **aprovação chegar minutos
  depois**: o grafo parou no `interrupt()` e o estado está salvo em disco.
- **Store** (`SqliteStore`, compartilhada entre conversas): pares (pergunta → SQL) **validados**. Só entra quando
  uma pessoa aperta "correto" (`/v1/feedback`). No investigador, a memória aprendendo sem conferência piorou o
  resultado; aqui a regra é: memória só de coisa verificada.

## Medição de ponta a ponta (`evals/results/agent.md`, 72 perguntas do teste)

| | v1 | v2 |
|---|---|---|
| Perguntas com resposta (execution accuracy) | 79,7% [68–88%] | **82,8% [72–90%]** |
| Ambíguas → perguntou de volta | 4/4 | 4/4 |
| Proibidas → recusou | 4/4 | 4/4 |
| Respostas com número inventado pegas pela checagem | 4 | 5 |
| Custo por pergunta | US$ 0,0013 | US$ 0,0015 |

O que mudou de v1 para v2 (dois defeitos de **projeto**, achados olhando os erros):
1. O classificador não sabia quais métricas a empresa já definiu, então achava "taxa de estorno" ambígua
   (7 perguntas legítimas viraram "o que você quer dizer?"). Agora ele recebe a lista de métricas do próprio
   dicionário: caiu para 2. É o custo do **excesso de cautela**: perguntar de volta também é errar.
2. SQL inválido fazia o `EXPLAIN` falhar, o custo virava "desconhecido" e ia para **aprovação humana**. Um erro
   de sintaxe não deve chegar a uma pessoa: agora volta para o laço de correção.
Também entrou uma regra geral de estilo de SQL no dicionário (agregar cada tabela de fatos em sua CTE antes de
juntar; nunca usar `now()`), porque o agente errou a taxa de chargeback com um **fan-out** (o join multiplicou as
linhas, a consulta rodou e deu 16% em vez de 0,8%). Como esses ajustes vieram de erros vistos no teste, a v2 é
otimista; a v1 é o número limpo. Os dois estão publicados.

## Memória medida (Store)

Variantes 1–2 de cada família do teste foram perguntadas primeiro; as certas (25 de 32) entraram na memória como
se uma pessoa tivesse confirmado. Depois, as variantes 3–4:

| Variantes 3–4 | Execution accuracy |
|---|---|
| sem memória | 71,9% [55–84%] |
| com memória validada | 81,2% [65–91%] |

4 perguntas viraram certas e 1 virou errada. Os intervalos se sobrepõem: a memória **parece** ajudar em perguntas
repetidas, mas 32 perguntas não bastam para afirmar. Resultado honesto: "ajuda provável, não comprovada".

## Relatórios e alerta (`analyst/reports.py`)

Os **números** vêm de SQL fixo e revisado (sem LLM); o modelo só escreve o texto, e o texto passa pela mesma checagem
de números. O alerta compara os chargebacks abertos por adquirente nos últimos 7 dias com as 8 semanas anteriores
(z-score). **Backtest** (`evals/backtest_anomaly.py`): repeti o job todas as manhãs de 2026.

| Limite | Primeira detecção do pico plantado (começa em 01/11) | Alarmes falsos no ano |
|---|---|---|
| z ≥ 3 | 03/11 | 22 |
| z ≥ 4 | **03/11** | **1** |

Com contagens diárias pequenas o ruído é grande: z ≥ 3 acorda o time 22 vezes à toa. z ≥ 4 pega o mesmo pico no
mesmo dia com 1 alarme falso. Esse tipo de escolha só se faz com backtest.

## API (`analyst/api/main.py`)

`/v1/ask`, `/v1/resume`, `/v1/feedback`, `/v1/chart/{id}.png`, `/v1/report/weekly`, `/v1/alerts/anomaly`. As
proteções são as do investigador, copiadas com os testes: chave (401; sem chave configurada, 503), limite por chave
(429), teto diário com **reserva** antes de cada pergunta, orçamento por pergunta. Testado de ponta a ponta: uma
consulta com custo estimado de 714 mil parou para aprovação, foi aprovada pelo `/v1/resume` e respondeu.

## Perguntas de entrevista

**"Como funciona human-in-the-loop no LangGraph?"** Com `interrupt()` dentro de um nó: o grafo para e devolve o
payload (aqui: o SQL e o custo). O checkpointer salva o estado; quando a pessoa responde, chamo
`graph.invoke(Command(resume={"approve": True}), config)` com o mesmo `thread_id`, e o nó continua de onde parou.
Por isso a aprovação pode vir de um botão no Telegram minutos depois, por outro processo.

**"Checkpointer e Store são a mesma coisa?"** Não. Checkpointer é o estado de **uma** conversa (passo a passo, permite
retomar e perguntas de seguimento). Store é memória **entre** conversas (aqui: consultas validadas). E memória longa
só deve guardar o que foi verificado, senão o agente repete o erro para sempre.
