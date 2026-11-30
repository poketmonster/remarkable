// Bookmarklet "Enviar a reMarkable" (versión legible).
// Sustituye ENDPOINT y TOKEN, y crea un marcador cuya URL sea la línea
// `javascript:...` del README (es este mismo código en una línea).
(function () {
  var ENDPOINT = 'https://XXXXXXXX.lambda-url.eu-west-1.on.aws/'; // salida EndpointUrl
  var TOKEN = 'PEGA_AQUI_TU_TOKEN';
  var FOLDER = ''; // vacío = carpeta por defecto (/Artículos)
  var q = '?token=' + encodeURIComponent(TOKEN) + '&url=' + encodeURIComponent(location.href);
  if (FOLDER) q += '&folder=' + encodeURIComponent(FOLDER);
  // Se abre en una ventanita: así no choca con la CSP de la web que estás leyendo.
  window.open(ENDPOINT + q, 'remarkable', 'width=440,height=260');
})();
