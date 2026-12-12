-- Prix en décimal exact à 3 décimales. BigQuery refuse les types
-- paramétrés (NUMERIC(5, 3)) dans un CAST : on arrondit un NUMERIC.
{% macro prix_decimal(colonne) -%}
    {{ return(adapter.dispatch('prix_decimal')(colonne)) }}
{%- endmacro %}

{% macro default__prix_decimal(colonne) -%}
    cast({{ colonne }} as numeric(5, 3))
{%- endmacro %}

{% macro bigquery__prix_decimal(colonne) -%}
    round(cast({{ colonne }} as numeric), 3)
{%- endmacro %}
