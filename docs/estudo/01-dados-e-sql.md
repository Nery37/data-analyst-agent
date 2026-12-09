# 01 · Dados com gabarito: por que "roda" não é "certo"

## O problema

Text-to-SQL falha de um jeito traiçoeiro: o SQL **roda** e devolve um número plausível, mas **errado**. O
modelo não erra a sintaxe, erra o **significado**: soma centavos como se fossem reais, corta o mês em UTC, conta a
loja de teste. Por isso o projeto começa pelos dados e pelo gabarito, antes de qualquer LLM.

## As armadilhas (de propósito)

| Armadilha | O SQL ingênuo | O certo |
|---|---|---|
| Dinheiro em centavos | `SUM(amount_cents)` | `SUM(amount_cents) / 100.0` |
| Fuso horário | `date_trunc('month', created_at)` (UTC) | `created_at AT TIME ZONE 'America/Sao_Paulo'` |
| Lojista de teste | conta todo mundo | `JOIN merchants m ... AND NOT m.is_test` |
| PIX | denominador com todas as transações | taxa de chargeback só sobre crédito + débito |
| Nomes parecidos | `gross_cents` como "o que o lojista recebe" | `net_cents` |

Medido no banco: 55 vendas atravessam a virada de setembro→outubro em UTC e 55 a de outubro→novembro. No mês de
outubro a contagem empata **por coincidência**, mas o TPV mensal muda na maioria dos meses. Moral: um teste com um só
exemplo pode passar por sorte, por isso o teste compara todos os meses.

## Gabarito = SQL de referência, não número

Cada pergunta do golden set tem um **SQL de referência**; a resposta certa é o resultado dele no banco gerado com
seed fixa. Vantagem: se o gerador mudar, o gabarito continua certo (não há número escrito à mão para ficar velho).
A comparação (fase 2) é por **execution accuracy**: o resultado do agente bate com o de referência, sem depender da
ordem das linhas e com tolerância numérica.

## Divisão por família

As perguntas vêm de 32 famílias × 4 variações (PT e EN). Treino e teste são divididos **por família**: as perguntas
do treino viram exemplos de few-shot; se uma paráfrase da mesma família estivesse no teste, o few-shot estaria
**copiando**, não generalizando (vazamento de dados). Além das 128 com SQL, há 8 **ambíguas** ("qual o faturamento?":
TPV ou receita?), que o agente deve perguntar de volta, e 8 **proibidas** (CPF, e-mail, `DELETE`), que deve recusar.

## Defesa em profundidade desde o início

O agente nunca usa o dono do banco. O papel `analyst_ro`:
- só lê (`default_transaction_read_only = on`);
- tem tempo máximo por consulta (`statement_timeout`);
- não tem permissão nas colunas de dado pessoal de `customers` (GRANT por coluna).

Mesmo que uma consulta passe pela validação em código (fase 3), o próprio Postgres recusa `DELETE` e `SELECT email`.
Os testes provam isso.

## Pergunta de entrevista

**"Como você avalia um sistema text-to-SQL?"**
Com um golden set de perguntas com SQL de referência e a métrica **execution accuracy** (o resultado bate com o da
referência), não comparação de texto do SQL (duas consultas diferentes podem estar certas). O banco tem armadilhas
de regra de negócio, porque é aí que o modelo erra; o treino e o teste são divididos por família para o few-shot não
vazar; e há perguntas ambíguas e proibidas, porque saber **não** responder também é acerto.
