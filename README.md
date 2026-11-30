# Enviar artículos web al reMarkable

Comparte un artículo desde el móvil (Android) o pulsa un marcador en el navegador del PC,
y en un par de minutos lo tienes en tu reMarkable como EPUB limpio: sin menús, anuncios
ni banners, con título, autor, fecha, imágenes y enlace al original.

```
 Android (HTTP Shortcuts) ─┐                    ┌──────────────────────── AWS ───────────────────────────┐
                           ├─ POST/GET + token ─▶ Lambda "ingest" ──async──▶ Lambda "process"             │
 PC (bookmarklet) ─────────┘                    │ (Function URL)            descarga → Readability → EPUB │
                                                │                           → rmapi → reMarkable Cloud    │
                                                │                           fallos (tras 2 reintentos)    │
                                                │                           → cola SQS (+ email opcional) │
                                                └─────────────────────────────────────────────────────────┘
```

- **ingest** responde al instante (comprueba el token y la URL) y lanza **process** en segundo plano.
  Se procesa cada envío en el momento, nada de tareas programadas.
- **process** descarga la página, saca el contenido con
  [Readability](https://github.com/buriy/python-readability), genera el EPUB (con las imágenes
  dentro, convertidas a JPEG/PNG y redimensionadas para la pantalla) y lo sube con
  [rmapi](https://github.com/ddvk/rmapi) a la carpeta indicada (por defecto `/Artículos`,
  que se crea si no existe). Si la URL es un PDF, lo sube tal cual.
- Usa el fork **ddvk/rmapi**, que es el que sigue mantenido: el original (juruen/rmapi) está
  archivado y dejó de funcionar con la sincronización actual de reMarkable.
- El token de tu reMarkable se guarda cifrado en **SSM Parameter Store**, nunca en el código.

**Coste:** sin costes fijos. Con ~10-12 envíos a la semana todo queda dentro de la capa
gratuita de AWS (Lambda, SQS, SSM estándar, logs con 30 días de retención). Si no se usa, 0 €.

---

## Qué necesitas

- Una cuenta de AWS y credenciales configuradas en tu PC (`aws configure` o `aws sso login`).
- [AWS SAM CLI](https://docs.aws.amazon.com/serverless-application-model/latest/developerguide/install-sam-cli.html).
- Python 3.13 (para `sam build`), o Docker y usar `sam build --use-container`.
- `make` y `curl` (vienen en macOS y Linux; en Windows usa WSL).
- Una cuenta de reMarkable con sincronización en la nube (Connect no es necesario para subir documentos).

En todos los comandos usa **la misma región** de AWS (en los ejemplos, `eu-west-1`).

## 1. Emparejar con tu reMarkable (una sola vez)

1. Abre <https://my.remarkable.com/device/browser/connect> e inicia sesión. Verás un código de 8 letras.
2. En tu PC, dentro del repositorio:

   ```bash
   pip install boto3          # opcional: si no, el script usa la CLI `aws`
   python scripts/emparejar.py --region eu-west-1
   ```

3. Pega el código. El script obtiene un *device token* de reMarkable y lo guarda como
   SecureString en SSM, en `/remarkable/device-token`.

Para revocarlo en el futuro, borra el dispositivo "desktop-linux" en my.remarkable.com.
Si un día deja de funcionar, repite este paso (sobrescribe el parámetro).

## 2. Desplegar en AWS

Genera un token secreto para proteger tu endpoint y guárdalo (lo usarán el móvil y el PC):

```bash
openssl rand -hex 24
# o: python -c "import secrets; print(secrets.token_hex(24))"
```

Compila y despliega:

```bash
sam build                  # o: sam build --use-container
sam deploy --guided --region eu-west-1
```

Respuestas para el asistente:

| Pregunta | Qué poner |
|---|---|
| Stack Name | `remarkable-articulos` |
| Parameter ApiToken | el token que acabas de generar |
| Parameter DeviceTokenParam | Intro (`/remarkable/device-token`) |
| Parameter DefaultFolder | Intro (`/Artículos`) u otra carpeta |
| Parameter NotificationEmail | tu email si quieres aviso cuando algo falle, o Intro para nada |
| `IngestFunction Function Url has no authentication. Is this okay?` | `y` (la protección es el token) |
| Save arguments to configuration file | `y` (las siguientes veces basta con `sam build && sam deploy`) |

Al terminar verás en *Outputs* la **`EndpointUrl`**, algo como
`https://abc123xyz.lambda-url.eu-west-1.on.aws/`. Es la URL que usarás a continuación.

Si pusiste email, AWS te manda un correo para confirmar la suscripción: acéptalo.

`samconfig.toml` (donde SAM guarda tus respuestas, token incluido) está en `.gitignore`: no lo subas al repositorio.

### Probar que funciona

```bash
curl -X POST "https://TU-ENDPOINT/" \
  -H "Authorization: Bearer TU_TOKEN" -H "Accept: text/plain" -H "Content-Type: text/plain" \
  -d "https://URL-DE-UN-ARTICULO-CUALQUIERA"
# → Enviado al reMarkable ✓
```

En uno o dos minutos debería aparecer en `/Artículos`. Para ver qué está pasando:

```bash
sam logs --stack-name remarkable-articulos --name ProcessFunction --tail --region eu-west-1
```

## 3. Android: compartir con "Enviar a reMarkable"

Usaremos la app gratuita y de código abierto **HTTP Shortcuts** (Google Play o F-Droid).
Los nombres exactos de los menús pueden variar un poco según la versión.

1. **Crear la variable que recibe lo compartido.** En la pantalla principal, menú ⋮ →
   *Variables* → **+** → tipo *Texto estático* (*Static Text*). Nombre: `compartido`.
   Déjala vacía y activa **"Permitir compartir en esta variable"**
   (*Allow 'Share…' into this variable*), eligiendo que reciba el **texto** compartido. Guarda.
2. **Crear el atajo.** Vuelve atrás → **+** → *Atajo HTTP normal* (*Regular Shortcut*).
   - Nombre: `Enviar a reMarkable` (elige un icono si quieres).
   - *Solicitud básica*: método **POST**, URL: tu **EndpointUrl**.
   - *Encabezados de la solicitud*:
     - `Authorization` → `Bearer TU_TOKEN`
     - `Accept` → `text/plain`
   - *Cuerpo de la solicitud*: tipo *Texto personalizado* (*Custom Text*), tipo de contenido
     `text/plain`, y como contenido inserta la variable `{compartido}` (botón `{}`).
   - *Gestión de la respuesta*: en caso de éxito, **mostrar un aviso (toast)** con la respuesta.
     Así verás "Enviado al reMarkable ✓" o el error.
3. Guarda. Como el atajo usa una variable que acepta contenido compartido, aparece en el menú
   **Compartir** de Android.

Ahora, en Chrome, Firefox, la app de un periódico, etc.: **Compartir → HTTP Shortcuts →
Enviar a reMarkable**. Da igual que la app comparta solo el enlace o "Título + enlace": el
servidor busca la URL dentro del texto.

**Opcional, elegir carpeta:** duplica el atajo, crea una variable de tipo *Selección*
(*Select*) llamada `carpeta` con opciones como `/Artículos`, `/Trabajo`, `/Leer luego`, y
cambia la URL a `https://TU-ENDPOINT/?folder={carpeta}`. Te preguntará la carpeta al compartir
(se crea si no existe; admite subcarpetas como `/Lectura/Tecnología`).

## 4. PC: bookmarklet

Crea un marcador nuevo en la barra de marcadores, llámalo `→ reMarkable` y pega esto como URL,
cambiando `TU-ENDPOINT` y `TU_TOKEN`:

```
javascript:(function(){var E='https://TU-ENDPOINT/',T='TU_TOKEN';window.open(E+'?token='+encodeURIComponent(T)+'&url='+encodeURIComponent(location.href),'remarkable','width=440,height=260');})();
```

Al pulsarlo en cualquier artículo se abre una ventanita que confirma el envío y se cierra sola.
Para enviar a otra carpeta, añade `+'&folder='+encodeURIComponent('/Trabajo')` antes de `,'remarkable'`.
La versión legible está en [`bookmarklet/enviar.js`](bookmarklet/enviar.js).

> El token va en la URL del marcador y queda en el historial del navegador. Para uso personal es
> razonable; si se filtra, genera otro y vuelve a desplegar con `sam deploy --parameter-overrides ApiToken=NUEVO`.

### Alternativa sin JavaScript

Si tu navegador bloquea scripts (p. ej. Brave con "Bloquear scripts"), los bookmarklets no
funcionan. Guarda en su lugar un marcador normal a:

```
https://TU-ENDPOINT/?token=TU_TOKEN
```

Abre una página con una caja donde pegas la URL del artículo (y, si quieres, la carpeta) y pulsas **Enviar**.

## Cuando algo falla

- **Respuesta inmediata con error** (token incorrecto, URL no válida): lo ves en el aviso del móvil
  o en la ventanita del PC.
- **Fallo al procesar** (la web bloquea robots, necesita JavaScript, es de pago, reMarkable no
  responde…): Lambda reintenta 2 veces y, si sigue fallando, deja el envío en la cola de errores
  (`FailedQueueUrl` en los Outputs) durante 14 días. Si configuraste email, te llega un aviso.
  El motivo está en los logs (`sam logs …` de arriba, o CloudWatch → grupo `ProcessLogGroup`).
- Para ver qué hay en la cola:

  ```bash
  aws sqs receive-message --queue-url "FAILED_QUEUE_URL" --max-number-of-messages 10 --region eu-west-1
  ```

- Si falla siempre con un error de autenticación de rmapi, vuelve a emparejar (paso 1).
- Si ya existe un documento con el mismo título en la carpeta, el nuevo se sube con la fecha y
  hora añadidas al nombre (no se sobrescribe nada).

## Probar la extracción en local

Para ver cómo queda un artículo antes de desplegar (no sube nada, solo genera el EPUB):

```bash
pip install -r requirements-dev.txt
python scripts/probar_local.py https://una-web.com/un-articulo -o salida/
pytest -q        # tests
```

## Estructura

```
template.yaml              Infraestructura (SAM): 2 Lambdas, capa rmapi, cola de errores, alarma opcional
src/ingest/app.py          Function URL: token + URL → invoca process en asíncrono
src/process/app.py         Orquesta: descarga → extrae → EPUB → sube
src/process/extract.py     Descarga y extracción con Readability (+ metadatos, imágenes lazy)
src/process/epubgen.py     Generación del EPUB con imágenes incrustadas
src/process/rmapi.py       Envoltorio de la CLI rmapi
layers/rmapi/Makefile      Descarga el binario de ddvk/rmapi (o lo compila con Go si no puede)
scripts/emparejar.py       Emparejado con my.remarkable.com → SSM
scripts/probar_local.py    Prueba local de extracción + EPUB
bookmarklet/enviar.js      Bookmarklet legible
```

## Actualizar o desinstalar

- Actualizar rmapi: cambia `RMAPI_VERSION` en `layers/rmapi/Makefile` y `sam build && sam deploy`.
- Borrarlo todo: `sam delete --stack-name remarkable-articulos --region eu-west-1` y
  `aws ssm delete-parameter --name /remarkable/device-token --region eu-west-1`.

## Limitaciones

- rmapi usa la API **no oficial** de reMarkable Cloud. Si reMarkable cambia su API puede dejar
  de funcionar hasta que el fork se actualice (basta con subir `RMAPI_VERSION` y redesplegar).
- Las webs con muro de pago, que exigen JavaScript para mostrar el texto o que bloquean robots
  (Cloudflare, etc.) pueden fallar: en ese caso el envío acaba en la cola de errores.
- Las imágenes SVG no se incluyen.
