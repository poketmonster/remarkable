# Capa de Lambda con el binario de rmapi (fork mantenido: github.com/ddvk/rmapi).
# `sam build` llama al objetivo build-RmapiLayer con ARTIFACTS_DIR definido.
# Lambda añade /opt/bin al PATH, así que el binario queda en /opt/bin/rmapi.
#
# 1º intenta descargar el binario publicado; si falla y tienes Go instalado,
# lo compila desde el código fuente de la misma versión.

RMAPI_VERSION ?= v0.0.35
RMAPI_ARCH    ?= arm64
RMAPI_URL     := https://github.com/ddvk/rmapi/releases/download/$(RMAPI_VERSION)/rmapi-linux-$(RMAPI_ARCH).tar.gz
TMP_DIR       := $(CURDIR)/.build-tmp

build-RmapiLayer:
	mkdir -p "$(ARTIFACTS_DIR)/bin" "$(TMP_DIR)"
	@if curl -fsSL "$(RMAPI_URL)" -o "$(TMP_DIR)/rmapi.tar.gz"; then \
	  echo "rmapi $(RMAPI_VERSION) descargado de $(RMAPI_URL)"; \
	  tar -xzf "$(TMP_DIR)/rmapi.tar.gz" -C "$(TMP_DIR)" && \
	  cp "$(TMP_DIR)/rmapi" "$(ARTIFACTS_DIR)/bin/rmapi"; \
	elif command -v go >/dev/null 2>&1; then \
	  echo "No se pudo descargar; compilando rmapi $(RMAPI_VERSION) con Go..."; \
	  test -d "$(TMP_DIR)/src" || git clone --depth 1 --branch $(RMAPI_VERSION) https://github.com/ddvk/rmapi.git "$(TMP_DIR)/src"; \
	  cd "$(TMP_DIR)/src" && CGO_ENABLED=0 GOOS=linux GOARCH=$(RMAPI_ARCH) \
	    go build -trimpath -ldflags "-s -w -X 'github.com/juruen/rmapi/version.Version=$(RMAPI_VERSION)'" \
	    -o "$(ARTIFACTS_DIR)/bin/rmapi" .; \
	else \
	  echo "ERROR: no se pudo descargar $(RMAPI_URL) y Go no está instalado." >&2; exit 1; \
	fi
	chmod +x "$(ARTIFACTS_DIR)/bin/rmapi"
