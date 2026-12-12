-- Médiane exacte (interpolée comme PERCENTILE_CONT) utilisable en agrégat.
-- BigQuery n'a PERCENTILE_CONT qu'en fonction analytique : on trie les
-- valeurs du groupe dans un tableau et on fait la moyenne des deux valeurs du
-- milieu (les mêmes si le nombre de valeurs est impair), ce qui donne
-- exactement PERCENTILE_CONT(0.5).
{% macro mediane(colonne) -%}
    {{ return(adapter.dispatch('mediane')(colonne)) }}
{%- endmacro %}

{% macro default__mediane(colonne) -%}
    percentile_cont(0.5) within group (order by {{ colonne }})
{%- endmacro %}

{% macro bigquery__mediane(colonne) -%}
    (
        array_agg({{ colonne }} ignore nulls order by {{ colonne }})[safe_offset(div(count({{ colonne }}) - 1, 2))]
        + array_agg({{ colonne }} ignore nulls order by {{ colonne }})[safe_offset(div(count({{ colonne }}), 2))]
    ) / 2
{%- endmacro %}
