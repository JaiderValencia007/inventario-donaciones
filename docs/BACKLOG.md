# Backlog de ZonaCero

## Roles

Cada usuario tiene un rol. El líder de punto no es un rol: es una asignación para una sola emergencia.

| Puede… | Ciudadano | Voluntario | Bodega | Coordinador | Admin |
|---|:-:|:-:|:-:|:-:|:-:|
| Reportar emergencias y ver el mapa | ✓ | ✓ | ✓ | ✓ | ✓ |
| Comprometerse a ir o llevar insumos | | ✓ | ✓ | ✓ | ✓ |
| Registrar recepciones y entregas con foto | | ✓ | ✓ | ✓ | ✓ |
| Ver familias (datos personales) | | solo las de sus entregas | ✓ | ✓ | ✓ |
| Crear y editar familias | | | | ✓ | ✓ |
| Aprobar movimientos y despachar | | | ✓ | | ✓ |
| Verificar y cerrar emergencias, nombrar líder | | | | ✓ | ✓ |
| Pedir insumos para un punto | | si es líder | | ✓ | ✓ |
| Aprobar usuarios, cambiar roles, ver auditoría | | | | | ✓ |

**Regla sin excepciones:** nadie aprueba lo que registró, ni el administrador. Para operar se necesitan al menos dos personas con permiso de aprobar.

## Cómo funcionará

### Stock con evidencia
```
Entrada:  registra + foto → PENDIENTE (no suma)     → otro aprueba → suma
                                                    → rechaza con motivo → no suma
Entrega:  registra → RESERVADO (nadie más lo usa)   → foto + otro aprueba → ENTREGADO
                                                    → rechaza → se libera
```
- Las cantidades ya no se editan: se corrigen con un **ajuste** que también se aprueba. Nada se borra, se **anula** con motivo.
- Los equipos (camillas) se prestan: `disponible → prestado → devuelto` o `dañado/perdido`.
- **En emergencias no se frena la ayuda:** bodega despacha de inmediato y el líder confirma lo recibido después.

### Emergencias
```
REPORTADA (sin verificar) → VERIFICADA → EN ATENCIÓN → CERRADA
                          ↘ DESCARTADA / DUPLICADA
```
1. **Reportar:** tipo, gravedad, descripción, foto opcional y ubicación GPS. El pin se puede mover o poner a mano si no hay GPS. Si hay otra emergencia activa a menos de 200 m, se avisa antes de duplicar.
2. **Verificar:** el reporte avisa solo a coordinadores. Al verificarlo, el push llega a todos los voluntarios.
3. **Pedir:** el líder publica necesidades: *5 camillas, 20 sueros, 2 paramédicos*. Si no hay en bodega, el pedido queda visible igual.
4. **Responder:** el voluntario marca «llevo 2 camillas», y pasa por `comprometido → en camino → recibido`. Todos ven **«Piden 5 · en camino 3 · recibidas 1»**, así no llegan 20 personas con lo mismo. Un compromiso sin movimiento vence a las 2 horas y la necesidad se reabre.
5. **Cerrar:** queda un resumen de qué se pidió, qué llegó, quién ayudó y cuánto tardó.

**Seguridad de las personas:** aviso fijo de llamar primero al **123**. El coordinador puede marcar un punto como «solo personal autorizado», que bloquea los compromisos de voluntarios.

## Diseño técnico

Se conserva Flask + Jinja y el diseño visual actual; no se reescribe con otro framework.

| Tema | Solución |
|---|---|
| Código | `app.py` pasa a paquete `zonacero/` con un blueprint por módulo: `auth`, `inventario`, `familias`, `entregas`, `emergencias`, `notificaciones`, `admin` |
| Base de datos | `psycopg` 3 con SQL directo, como hoy. Migraciones numeradas en `migrations/*.sql`. Conexión por el *session pooler* de Supabase, porque Render no sale por IPv6 |
| Stock | Función única `aplicar_movimiento()` en transacción con `SELECT … FOR UPDATE`. Es el único código que cambia existencias |
| Acceso | Flask-Login, contraseñas con Werkzeug, CSRF de Flask-WTF, Flask-Limiter y decorador `@requiere("permiso")`. Todo exige login por defecto |
| Fotos | Bucket privado con enlaces temporales. Pillow valida, reduce y quita los metadatos GPS |
| Mapa | Leaflet + OpenStreetMap, sin llave ni costo |
| Avisos | `manifest` + service worker + `pywebpush`. El aviso se guarda primero en BD, así que también se ve en la app. El service worker solo guarda archivos estáticos, nunca datos personales |

**Tablas nuevas:** `usuarios`, `auditoria`, `movimientos`, `evidencias`, `emergencias`, `emergencia_historial`, `necesidades`, `compromisos`, `notificaciones`, `push_suscripciones`.

**Cambios en las actuales:** `donaciones` agrega `tipo` (consumible/equipo) y el vencimiento pasa a opcional; `entregas` agrega estado y usuario responsable; `familias` usa un `id` para que el documento no aparezca en las URL.

**Se reutiliza:** `estado_vencimiento`, `val`, `form_value`, la validación de disponibilidad y la alerta de entrega reciente de [app.py](app.py); [base.html](templates/base.html), [_list_head.html](templates/_list_head.html) y [style.css](static/style.css).

## Backlog

Prioridad: **A** imprescindible, **B** importante, **C** puede esperar.

### Sprint 1: Base segura
| ID | Historia | P | Se acepta cuando |
|---|---|:-:|---|
| ZC-01 | Datos en Postgres | A | Las funciones actuales operan igual y los datos sobreviven a un reinicio |
| ZC-02 | Login y cierre de sesión | A | Sin sesión, toda URL lleva al login; 5 intentos fallidos bloquean temporalmente |
| ZC-03 | Registro y consentimiento | A | La cuenta nace como ciudadano y guarda la aceptación de datos; «quiero ser voluntario» queda pendiente |
| ZC-04 | Administrar usuarios | A | El admin aprueba, cambia rol y suspende (con efecto inmediato); no puede quitarse el último admin |
| ZC-05 | Permisos por rol | A | Una URL directa sin permiso da 403, no solo se oculta el botón |
| ZC-06 | Auditoría | A | Queda quién, qué, cuándo, y valor anterior y nuevo |
| ZC-07 | Recuperar contraseña | B | El admin genera un enlace de un solo uso que vence en 1 hora (sin depender de correo) |

### Sprint 2: Inventario con evidencias
| ID | Historia | P | Se acepta cuando |
|---|---|:-:|---|
| ZC-10 | Recepción con foto | A | Sin foto no se guarda; queda pendiente y no suma |
| ZC-11 | Bandeja de aprobaciones | A | Aprobar suma una sola vez aunque se haga doble clic; rechazar exige motivo; nadie aprueba lo propio |
| ZC-12 | Entrega con evidencia | A | Reserva al crear; dos entregas simultáneas nunca dejan stock negativo |
| ZC-13 | Ajustes y anulaciones | A | Desaparecen «editar cantidad» y «eliminar»; todo queda en el historial |
| ZC-14 | Insumos médicos y equipos | A | Se registran camillas sin vencimiento; lo vencido no se puede entregar |
| ZC-15 | Historial por producto | B | Se ve cada movimiento con responsable, aprobador y fotos |
| ZC-16 | Préstamo y devolución | B | Se sabe quién tiene cada equipo y desde cuándo |

### Sprint 3: Emergencias
| ID | Historia | P | Se acepta cuando |
|---|---|:-:|---|
| ZC-20 | Reportar con ubicación | A | Funciona con GPS, sin permiso de GPS y moviendo el pin |
| ZC-21 | Mapa y lista | A | Muestra gravedad, estado y «cómo llegar»; se actualiza cada 30 s |
| ZC-22 | Verificar y cerrar | A | Solo coordinador o admin; cada cambio queda en el historial |
| ZC-23 | Líder de punto | A | Puede pedir insumos solo en su emergencia |
| ZC-24 | Pedir insumos o personal | A | Muestra pedido, en camino y recibido, y si hay en bodega |
| ZC-25 | Comprometerse a llevar | A | No se puede exceder lo que falta; vence a las 2 h |
| ZC-26 | Despacho de bodega | A | Descuenta stock y el líder confirma lo recibido |
| ZC-27 | Punto restringido y aviso 123 | A | Un punto restringido no acepta compromisos de voluntarios |

### Sprint 4: Avisos y puesta en marcha
| ID | Historia | P | Se acepta cuando |
|---|---|:-:|---|
| ZC-30 | App instalable | A | Se instala en Android e iPhone |
| ZC-31 | Push de emergencias | A | Llega con la app cerrada y abre la emergencia |
| ZC-32 | Centro de avisos | B | Se ven aprobaciones, rechazos y emergencias sin leer |
| ZC-33 | Panel de inicio | B | Pendientes, por vencer, stock bajo y emergencias activas |
| ZC-34 | Respaldo de datos | A | Copia periódica de la BD y una restauración probada |
| ZC-35 | Política de datos | A | Página publicada y texto revisado por un responsable |

### Después (C)
Reportar sin señal, avisos según cercanía, WhatsApp/SMS, reportes PDF/Excel, QR para equipos, portal del donante.

