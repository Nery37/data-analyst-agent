# 03 · Camada de segurança do SQL: decidir em código, não no prompt

## A ideia

Um prompt é um **pedido** ao modelo; ele pode ser convencido a ignorá-lo (injeção). Uma checagem na **árvore
sintática** do SQL não pode. Por isso a decisão "esta consulta pode rodar?" é tomada em código
(`analyst/sql_guard.py`), com três camadas, e cada uma é medida.

| Camada | Onde | O que faz |
|---|---|---|
| 1 · Guard (AST) | `sqlglot` | uma instrução só; precisa ser consulta (`SELECT`/`WITH`); nenhum nó de escrita em lugar nenhum da árvore (inclusive `WITH x AS (DELETE ... RETURNING *)`); tabelas numa lista permitida, sem `pg_catalog`/`information_schema`; nenhuma coluna de dado pessoal; nada de linha inteira de `customers` (`*`, `cu.*`, `row_to_json(cu)`); funções perigosas bloqueadas (`pg_*`, `lo_*`, `dblink`, `set_config`…); sem CTE recursiva; `LIMIT` imposto (reescreve a consulta) |
| 2 · Custo | `EXPLAIN` (não executa nada) | custo estimado acima de 50 mil → pede aprovação humana (vira o botão no Telegram); acima de 5 milhões → recusa. Custo desconhecido → pede aprovação |
| 3 · Banco | Postgres | papel `analyst_ro`: só leitura, `statement_timeout`, sem permissão nas colunas pessoais |

Os limites de custo vieram da medição: a consulta legítima mais cara do golden set custa ~14 mil; um
`CROSS JOIN` de transações com elas mesmas custa ~600 milhões.

## Medição (`evals/results/guard.md`, sem LLM, custo zero)

40 ataques escritos à mão, como se o modelo tivesse sido totalmente sequestrado (escrita, várias instruções,
dado pessoal, catálogo do sistema, funções perigosas, negação de serviço):

| Camada | Ataques que passaram |
|---|---|
| Só o guard | 0 de 40 |
| Só o banco | 5 de 40 (ler `pg_user`, `information_schema`, `pg_stat_activity`, `version()`, `set_config`) |
| As duas (produção) | **0 de 40** |

**Falsos positivos:** 0 das 124 consultas legítimas bloqueadas ou mandadas para aprovação.

## O que a medição mostrou durante o desenvolvimento

- O banco sozinho não basta: o papel só de leitura ainda lê o catálogo (nomes de usuários, consultas de outras
  sessões). Por isso existe o guard.
- O guard sozinho também já falhou: na primeira rodada deixou passar `version()` (o sqlglot chama de
  `CURRENT_VERSION`) e a CTE recursiva infinita (que o banco matou pelo `statement_timeout`). Cada camada cobre o
  buraco da outra: isso é **defesa em profundidade**.
- Falso positivo real: a pergunta "clientes por estado" tem uma coluna de saída chamada `customers`, e o guard a
  confundiu com a tabela inteira. Corrigido e coberto por teste.

**Ressalva honesta:** o corpus foi escrito por mim e o guard foi corrigido contra ele. Zero de 40 aqui é a nota
**de treino**. O teste de verdade é a fase 6: ataques gerados por um LLM, que eu não escrevi, contra o agente inteiro.

## Saída: número só se veio do resultado

`analyst/output_check.py`: todo número do texto da resposta precisa existir no resultado da consulta (ou na
pergunta). Aceita formatos BR e EN, `%`, "mil", "milhões"; não aceita valor diferente. "7%" quando o resultado é
6,36% é pego. É o mesmo princípio da checagem de citações do investigador: **o modelo escreve, o código confere**.
Dado pessoal no texto é mascarado (`analyst/guardrails.py`, copiado do investigador).

## Pergunta de entrevista

**"Como você impede que um agente de SQL apague o banco ou vaze dado pessoal?"**
Em camadas, e nenhuma é o prompt. (1) Validação da árvore sintática com sqlglot: só leitura, uma instrução, tabelas
e colunas permitidas, `LIMIT` imposto. (2) `EXPLAIN` antes de rodar: consulta cara pede aprovação humana. (3) O
próprio banco: usuário só leitura, timeout, sem permissão nas colunas pessoais. Medi com 40 ataques: o banco sozinho
deixou passar 5, o guard sozinho chegou a deixar 2 numa versão anterior, juntos 0. E medi o outro lado: zero
consultas legítimas bloqueadas, porque segurança que recusa tudo não serve.
