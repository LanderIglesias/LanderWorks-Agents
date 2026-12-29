# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

HTML, CSS y JavaScript estáticos, sin framework ni build, servidos por FastAPI.

## Users

Quien evalúa el portfolio en una entrevista. Lo abre en local, elige un rol, pregunta y quiere comprobar de dónde sale la respuesta.

## Product Purpose

Responder preguntas sobre el manual público de GitLab citando la sección de origen, y enseñar cómo se encontró. Funciona si el visitante puede contrastar cada afirmación con su fuente y ver que el rol cambia lo que se busca.

## Positioning

Los permisos se aplican dentro de la búsqueda, no después: el modelo nunca recibe un texto que el rol no puede ver. La configuración que responde es la misma que mide la evaluación publicada en el README.

## Constraints

- Los roles son simulados y todo el contenido es público. La página lo dice siempre.
- La negativa es idéntica si la respuesta no existe o si el rol no puede verla. Nunca se indica que hay contenido restringido.
- El texto del modelo y del manual se pinta como texto, nunca como HTML. CSP sin código en línea ni recursos externos.
- Las cifras y afirmaciones de la página salen del README; no se inventan.
- La interfaz está en inglés. No está afiliada a GitLab.

## Accessibility

Uso completo con teclado, etiquetas visibles, resultado anunciado a lectores de pantalla y contraste mínimo de 4,5:1 en el texto. Sin auditoría formal de WCAG.
