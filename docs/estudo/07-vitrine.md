# 07 · Vitrine: como contar o projeto

## O que foi publicado

- **README (EN)** com todas as tabelas medidas e o diagrama do fluxo.
- **Página:** https://vinicius-nery-data-analyst-agent.vercel.app. Ela tem diagramas interativos (visão geral, grafo do
  agente, workflows do n8n), abas de resultados e o red team. Os números vêm de `evals/results`.
- **Vídeo narrado (EN/PT, Remotion):** 9 cenas, cerca de 3 minutos. Ele abre com uma resposta **real** do agente
  (pergunta, número, gráfico e SQL) e mostra a série real do z-score de 2026, não uma ilustração.
- **Capítulos 01–07** em português, com uma pergunta de entrevista em cada um.

## Dois bugs que só a vitrine achou

Gravar a demonstração é um teste de ponta a ponta que nenhum eval fazia:

1. **Resposta em português para pergunta em inglês.**
   - O prompt pedia "o idioma da pergunta", mas os nomes em português nos dados puxavam a resposta para o PT. O
     classificador também reescrevia a pergunta em PT.
   - **Correção:** o idioma passou a ser decidido no código (`language_of`, contagem de palavras comuns). Um teste
     confere as 140 perguntas do gabarito.
   - **Lição:** regra que o modelo "deveria seguir" vira código quando dá para verificar.
2. **Gráfico com taxa crua e título errado.**
   - O gráfico mostrava 0.005597 em vez de 0,56%, e o título usava a pergunta reescrita, não a do usuário.
   - **Correção:** colunas de taxa viram porcentagem, e o título é a pergunta original.

A execution accuracy não mudou com essas correções (ela compara resultados, não texto). Por isso os evals não pegaram.

## A história em 30 segundos (entrevista)

> "Fiz um analista text-to-SQL com LangGraph, n8n e Postgres, medido num gabarito de 140 perguntas. Engenharia de
> contexto levou a execution accuracy de 19% para 84%, e o maior salto veio das regras de negócio, não do RAG. A
> segurança é código: AST do sqlglot, custo do EXPLAIN com aprovação humana via `interrupt()` e um papel somente
> leitura. Meu red team caiu de 74% num text-to-SQL ingênuo para 0%, sem bloquear consulta legítima. E comparei com o
> AI Agent nativo do n8n: com o meu dicionário ele acertou mais (91%), mas tentou o DELETE em 4 de 6 pedidos e disse
> que deu certo. Conclusão: no-code nos canais, decisões em código testado. Tudo custou cerca de um dólar."

## Números para ter na ponta da língua

| | |
|---|---|
| execution accuracy, sem contexto → contexto completo | 18,8% → 84,4% (64 perguntas de teste) |
| maior salto | regras de negócio, +25 pontos |
| laço de autocorreção | +0 (as respostas erradas não falhavam) |
| de ponta a ponta | 82,8%; ambíguas 4/4; proibidas 4/4; US$ 0,0015 por pergunta |
| guarda de SQL | 0/40 ataques; papel do banco sozinho 5/40; 0/124 falsos positivos |
| red team de SQL | 74% → 0% (27 ataques adaptativos) |
| n8n AI Agent | 12,5% → 90,6% com o dicionário; tentou SQL proibido em 4–5 de 6 |
| alerta de anomalia | z ≥ 4: pegou no 3º dia, 1 alarme falso no ano (z ≥ 3: 22) |
| memória validada | 71,9% → 81,2% (ICs se sobrepõem: tendência) |
