# diario-docente-aumentado
El Diario del Docente Aumentado

## Filtros de calidad (desde enero de 2027)

- **Novedad:** ningún enlace publicado vuelve a salir en 180 días, se descartan noticias con título casi igual a lo publicado en 60 días y las páginas fijas de `sources.json` solo vuelven si cambiaron y pasaron 60 días. Ya no se rellena con piezas publicadas: un día flojo da una edición más corta.
- **Prompt del día:** la categoría y la estrategia del libro rotan por fecha. Si el prompt se parece a alguno de los últimos 30, se pide otro y, si no sale uno distinto, se usa `banco_prompts.json`.
- **Contenido interno:** `internos.json` define los feeds propios (Mentinno Insights) y las piezas fijas del ecosistema El Docente Aumentado. Cada edición lleva una; una pieza fija no se repite antes de 45 días.
- **Control de calidad:** con algo repetido o menos de 4 piezas, la edición queda en la web pero no se envía por Doppler y llega un aviso a Slack. Para enviarla igual: ejecutar la edición diaria con la opción "Enviar la edición retenida". El resultado diario queda en `registro/calidad-AAAA-MM.jsonl` y el estado de piezas y páginas en `estado_diario.json`.
- **Prueba:** el flujo "Prueba de la edición con filtros" genera la edición del día y la envía solo a la lista interna del editor, sin publicar ni guardar nada.
- **Reporte quincenal:** "Reporte quincenal de Doppler" envía al editor, los días 1 y 16, el resumen de la quincena anterior; el del día 1 agrega el cierre del mes. El correo del editor va en el secreto `REPORTE_EMAIL` y nunca en el repositorio, que es público.
