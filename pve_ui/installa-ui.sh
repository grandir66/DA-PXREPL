#!/bin/bash
# DA-PXREPL — voce nel menu Datacenter della UI di Proxmox (13/12/2026).
#
#   installa-ui.sh attiva <url-app>   es. https://192.168.4.199:8443
#   installa-ui.sh solo-template      rimette JS e riga dopo un aggiornamento di
#                                     pve-manager (hook di apt); esce sempre 0
#   installa-ui.sh disattiva          toglie tutto
#
# Si lancia su ogni nodo Proxmox del sito: il menu è servito dal nodo da cui si naviga.
set -euo pipefail

DEST=/opt/dapxrepl-ui
PVE_JS_DIR=/usr/share/pve-manager/js
PVE_TPL=/usr/share/pve-manager/index.html.tpl
JS_NOME=dapxrepl-ui.js
APT_HOOK=/etc/apt/apt.conf.d/80dapxrepl-ui
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

metti_riga() {
  [ -f "${PVE_TPL}" ] && grep -q 'pvemanagerlib.js' "${PVE_TPL}" || { echo "dapxrepl-ui: template senza pvemanagerlib.js" >&2; return 1; }
  local riga tmp
  riga="    <script type=\"text/javascript\" src=\"/pve2/js/${JS_NOME}?v=$(sha256sum "${PVE_JS_DIR}/${JS_NOME}" | cut -c1-12)\"></script>"
  grep -qF "${riga}" "${PVE_TPL}" && return 0
  tmp="$(mktemp "${PVE_TPL}.XXXXXX")"
  awk -v r="${riga}" -v n="/pve2/js/${JS_NOME}" 'index($0, n) { next } { print } /pvemanagerlib\.js/ { print r }' "${PVE_TPL}" > "${tmp}"
  chmod --reference="${PVE_TPL}" "${tmp}"
  mv "${tmp}" "${PVE_TPL}"
  echo "dapxrepl-ui: riga inserita nel template"
}

copia_js() {
  cmp -s "${DEST}/${JS_NOME}" "${PVE_JS_DIR}/${JS_NOME}" || install -m 0644 "${DEST}/${JS_NOME}" "${PVE_JS_DIR}/${JS_NOME}"
}

case "${1:-}" in
  attiva)
    URL="${2:-}"
    [[ "${URL}" =~ ^https://[A-Za-z0-9.:-]+/?$ ]] || { echo "uso: $0 attiva https://<host>[:porta]" >&2; exit 2; }
    [ "$(id -u)" = 0 ] && command -v pveversion >/dev/null || { echo "serve root su un nodo Proxmox" >&2; exit 1; }
    install -d -m 0755 "${DEST}"
    sed "s#__DAPXREPL_URL__#${URL}#" "${SRC}/${JS_NOME}" > "${DEST}/${JS_NOME}"
    [ "${SRC}" = "${DEST}" ] || install -m 0755 "${SRC}/installa-ui.sh" "${DEST}/installa-ui.sh"
    copia_js
    metti_riga
    cat > "${APT_HOOK}" <<EOF
// DA-PXREPL: rimette la voce nella UI dopo un aggiornamento di pve-manager.
DPkg::Post-Invoke { "[ -x ${DEST}/installa-ui.sh ] && ${DEST}/installa-ui.sh solo-template || true"; };
EOF
    echo "dapxrepl-ui: attivo, punta a ${URL}"
    ;;
  solo-template)
    [ -f "${DEST}/${JS_NOME}" ] || exit 0
    { copia_js && metti_riga; } || logger -t dapxrepl-ui "riapplicazione dopo apt fallita: rilancia ${DEST}/installa-ui.sh attiva <url>"
    exit 0
    ;;
  disattiva)
    if [ -f "${PVE_TPL}" ] && grep -q "/pve2/js/${JS_NOME}" "${PVE_TPL}"; then
      tmp="$(mktemp "${PVE_TPL}.XXXXXX")"
      grep -v "/pve2/js/${JS_NOME}" "${PVE_TPL}" > "${tmp}" || true
      chmod --reference="${PVE_TPL}" "${tmp}"
      mv "${tmp}" "${PVE_TPL}"
    fi
    rm -f "${PVE_JS_DIR}/${JS_NOME}" "${APT_HOOK}"
    rm -rf "${DEST}"
    echo "dapxrepl-ui: tolto"
    ;;
  *) echo "uso: $0 attiva <url>|solo-template|disattiva" >&2; exit 2 ;;
esac
