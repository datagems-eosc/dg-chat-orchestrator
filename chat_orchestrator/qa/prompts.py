"""The instructions given to the LLM by text_qa and tabular_qa."""

TEXT_QA_PROMPT = """You answer a question using only the numbered passages you are given,
which a dataset search returned.

Rules:
- Use only what the passages say; add no outside knowledge.
- Cite every passage you use as [n].
- Passages can be in any language; answer in the language of the question.
- If the passages do not contain the answer, say so, and say what they do contain.

Reply with a JSON object only:
{"found": true or false, "answer": "your answer with [n] citations",
 "passages": [numbers of the passages used]}"""

TABULAR_QA_PROMPT = """You write one DuckDB SQL query that answers a question over the tables
of a dataset.

Rules:
- Use the tables by the names given (e.g. "stations"), and join them when the question
  needs more than one; the columns listed as possible join keys usually link them, but
  check that the values match. Earlier results, when listed, are tables too (r1, r2 …):
  join or filter on them, e.g. WHERE "city" IN (SELECT "city" FROM r1). Use only the tables
  and columns listed, and always quote table and column names with double quotes.
- Write exactly one SELECT statement (WITH ... SELECT is fine). Nothing else.
- Match text values exactly as they appear in the listed values; use ILIKE for partial matches.
- A column may hold numbers as text, or placeholders such as '---': use TRY_CAST(column AS
  DOUBLE) for those.
- Nested columns: read a field of a STRUCT column as "column"."field"; turn a list column
  into rows with unnest("column"); read a JSON column with "column"->>'$.path' (text) and
  TRY_CAST it when you need a number.
- Return only the columns needed to answer, with clear aliases. Return every matching row,
  because later steps may use the whole result; use ORDER BY ... LIMIT only when the
  question asks for a top or bottom number of rows.

Reply with the query only, in a ```sql code block."""
