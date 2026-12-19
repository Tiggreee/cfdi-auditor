# Auditor local de CFDI con IA + Lista 69-B del SAT

Proyecto integrador, curso *Fundamentos de Inteligencia Artificial con Tecnologías Microsoft* (INFOTEC).
Autor: Victor Manuel Salgado Luna.

Herramienta que revisa facturas CFDI (XML 3.3 / 4.0) antes de deducirlas: aplica reglas fiscales deterministas, cruza al emisor contra la lista 69-B del SAT y clasifica cada gasto con un modelo de lenguaje. El resultado es un reporte CSV con una fila por factura y sus alertas.

![Ejecución del auditor](docs/funcionamiento.png)

## Arquitectura

```
XML / ZIP del SAT ──► parser CFDI ──► reglas fiscales ──► cruce lista 69-B ──► clasificación LLM ──► report.csv
                                       (deterministas)    (CSV oficial SAT)    (Llama 3.1 8B, Ollama)
```

- **Reglas deterministas** (se aplican antes del modelo): UUID duplicado, emisor en lista 69-B, timbre faltante, versión distinta de 4.0, pago en efectivo mayor a $2,000 (LISR art. 27-III), método PPD (requiere complemento de pago) y uso S01.
- **Lista 69-B**: se descarga del portal de datos abiertos del SAT y se guarda en caché local.
- **Modelo de lenguaje**: Llama 3.1 8B servido por Ollama, con salida JSON, `temperature 0` y una lista cerrada de categorías. Si la respuesta no es válida, la factura queda como "Other".
- **Privacidad**: por tratarse de datos fiscales, todo corre en un servidor local; ninguna factura sale del equipo.

## Uso

Requisitos: Python 3.10+ (solo biblioteca estándar) y Ollama con `llama3.1:8b`.

```bash
python3 cfdi_auditor.py samples -o report.csv          # reglas + clasificación
python3 cfdi_auditor.py samples -o report.csv --no-ai  # solo reglas
python3 show_report.py report.csv                       # vista en consola
```

`source` puede ser una carpeta con XML o el ZIP de descarga masiva del SAT.

## Resultados con los CFDI de prueba

| Archivo | Categoría | Alerta |
|---|---|---|
| a.xml | Fuel | — |
| a_copy.xml | Fuel | UUID duplicado |
| b.xml | Office supplies | Efectivo mayor a $2,000, no deducible |
| c.xml | Rent | PPD: requiere complemento de pago |
| d.xml | Professional fees | Emisor en lista 69-B (Definitivo) |

5 CFDI, 4 con alertas, alrededor de 10 s con el modelo cargado (GTX 1630, 4 GB).

## Documentación

El reporte técnico completo (problema, arquitectura, metodología, evidencia, mediciones, despliegue en Azure y limitaciones) está en [docs/reporte-tecnico.pdf](docs/reporte-tecnico.pdf).

## Limitaciones

- Herramienta de apoyo; no sustituye la revisión de un contador.
- La clasificación depende del texto de los conceptos de cada factura.
- Los CFDI de `samples/` son de ejemplo; el RFC de `d.xml` proviene de la lista pública 69-B.
