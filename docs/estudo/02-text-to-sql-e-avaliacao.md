# 02 · Text-to-SQL e o eval harness: o que cada ingrediente vale

## A métrica: execution accuracy

Não se compara o **texto** do SQL (duas consultas diferentes podem estar certas). Roda-se a consulta do modelo e a de
referência e compara-se o **resultado** (`analyst/compare.py`):
- ordem das linhas ignorada, quantidade de linhas tem que bater;
- cada coluna da referência precisa de uma coluna do modelo com os mesmos valores (colunas extras são permitidas:
  um `id` ao lado do nome não é erro);
- números com tolerância (`ROUND(x, 4)` contra `x` é a mesma resposta), mas centavos contra reais (×100) é erro;
- em respostas com várias linhas os **pares** têm que bater (adquirente A com a taxa de A, não a de B).

A política está escrita e testada (`tests/test_compare.py`) porque ela decide a nota.

## A ablação (64 perguntas do teste, gpt-4.1-mini, IC de Wilson 95%)

| Variante | O que entra no prompt | Execution accuracy | Custo |
|---|---|---|---|
| a · zero-shot | só `tabela(coluna tipo)` | 18,8% [11–30%] | US$ 0,027 |
| b · schema RAG | tabelas recuperadas + descrição das colunas | 34,4% [24–47%] | US$ 0,039 |
| c · + regras de negócio | b + regras (TPV, fuso, lojista de teste…) | 59,4% [47–71%] | US$ 0,049 |
| d · + few-shot dinâmico | c + 3 perguntas parecidas do treino com o SQL certo | 78,1% [67–86%] | US$ 0,057 |
| e · + autocorreção | d + executa, lê o erro, corrige (máx. 2) | 78,1% [67–86%] | US$ 0,058 |
| f · contexto inteiro | dicionário todo + regras + few-shot + autocorreção | **84,4% [74–91%]** | US$ 0,082 |

Resultado detalhado: `evals/results/sql_ablation.md` e `.json` (inclui o SQL de cada resposta).

## O que os números ensinam

1. **O zero-shot "roda" e erra.** 64 de 64 consultas executaram sem erro, e só 18,8% estavam certas. Exemplo real:
   o modelo inventou `status = 'captured'` (o valor certo é `approved`), a consulta devolveu NULL e "funcionou".
   E usou `now()` em vez da data de referência.
2. **Regra de negócio vale mais que schema.** De b para c: +25 pontos. O modelo não tem como adivinhar que "taxa de
   chargeback" exclui PIX do denominador ou que lojista de teste não conta. Isso é **engenharia de contexto**.
3. **Few-shot dinâmico ensina o estilo da casa.** +19 pontos: um exemplo certo mostra o padrão de fuso
   (`TIMESTAMP '...' AT TIME ZONE`), o `JOIN merchants ... NOT is_test` e o `/ 100.0` de uma vez.
4. **A autocorreção não ajudou (0 pontos).** Ela só conserta o erro que **aparece**: erro de sintaxe ou resultado
   vazio. Os erros que sobraram são **semânticos**: a consulta roda, devolve um número, e o número está errado
   (somou valor em vez de contar transações; usou `CURRENT_DATE` em vez de 30/11/2026). Nenhum laço de
   autocorreção pega isso: só um gabarito pega.
5. **Com 10 tabelas, RAG de schema perde para o contexto inteiro.** A busca acerta as tabelas (recall 100% com
   4,5 tabelas em média, `evals/results/schema_recall_k2.json`), mas o contexto recortado perde regras que ajudariam
   (taxa de estorno errou 4 de 4 com RAG e 1 de 4 com tudo). Custo do contexto inteiro: +40% por pergunta, ainda
   ~US$ 0,0013. **Decisão:** o agente usa o contexto inteiro. RAG de schema passa a valer quando o schema não cabe no
   prompt (centenas de tabelas), e a peça já está pronta e medida para isso.

## Honestidade do experimento

- Treino e teste divididos por família: os exemplos de few-shot nunca são paráfrases da pergunta testada.
- As palavras-chave em português do dicionário foram acrescentadas olhando o recall de **todas** as perguntas
  (incluindo teste). Isso afeta só o recall de tabelas, não o gerador.
- Depois de ver os erros do teste, **não** mudei o prompt para "consertar" esses casos: o número publicado é o da
  primeira rodada. Os erros restantes viram pauta (ex.: regra explícita "nunca use now()").

## Perguntas de entrevista

**"Seu agente de SQL se autocorrige. Isso resolve?"** Não. Autocorreção pega erro **visível** (sintaxe, resultado
vazio). Os erros que sobram em produção são semânticos: rodam e devolvem um número errado. Medi: a autocorreção
somou 0 pontos sobre o few-shot. O que pega erro semântico é gabarito (execution accuracy) e regra de negócio no
contexto.

**"Precisa de RAG para o schema?"** Depende do tamanho. Com 10 tabelas, o dicionário inteiro coube no prompt e
acertou 84% contra 78% com recorte. Com centenas de tabelas o recorte vira obrigatório; aí o que se mede é o
**recall de tabelas** (a tabela certa veio?) antes da acurácia.
