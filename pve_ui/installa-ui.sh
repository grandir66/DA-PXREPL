#!/bin/bash
# DA-PXREPL nella UI di Proxmox (13/12/2026).
#
#   installa-ui.sh chiave <url-app>   legge dallo STDIN la chiave del pannello (la crea un admin
#                                     in DA-PXREPL) e la scrive in /etc/dapxrepl-ui/pannello.json 0600
#   installa-ui.sh attiva <url-app>   es. https://192.168.50.199: voce nel menu Datacenter; se c'è
#                                     /etc/dapxrepl-ui/pannello.json anche la voce nel menu di ogni
#                                     VM e CT e il servizio dapxrepl-ui sulla porta 8009
#   installa-ui.sh solo-template      rimette JS e riga dopo un aggiornamento di pve-manager
#                                     (hook di apt); esce sempre 0
#   installa-ui.sh disattiva          toglie tutto
#
# Si lancia su ogni nodo Proxmox del sito: la UI è servita dal nodo da cui si naviga.
set -euo pipefail

DEST=/opt/dapxrepl-ui
PVE_JS_DIR=/usr/share/pve-manager/js
PVE_TPL=/usr/share/pve-manager/index.html.tpl
JS_NOME=dapxrepl-ui.js
APT_HOOK=/etc/apt/apt.conf.d/80dapxrepl-ui
CONF_DIR=/etc/dapxrepl-ui
CONF=/etc/dapxrepl-ui/pannello.json
UNIT=/etc/systemd/system/dapxrepl-ui.service
SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RE_URL='^https://[A-Za-z0-9.:-]+/?$'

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

scrivi_unita() {
  cat > "${UNIT}" <<EOF
[Unit]
Description=DA-PXREPL - pannello della VM nella UI di Proxmox (porta 8009)
After=network-online.target pve-cluster.service pveproxy.service
Wants=pve-cluster.service

[Service]
ExecStart=/usr/bin/python3 ${DEST}/pannello_server.py
Restart=on-failure
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
}

case "${1:-}" in
  chiave)
    URL="${2:-}"
    [[ "${URL}" =~ ${RE_URL} ]] || { echo "uso: $0 chiave https://<host> < file-con-la-chiave" >&2; exit 2; }
    IFS= read -r CHIAVE || true
    [[ "${CHIAVE}" =~ ^dapxpve_[A-Za-z0-9_-]{20,}$ ]] || { echo "dapxrepl-ui: chiave assente o non valida sullo stdin" >&2; exit 2; }
    install -d -m 0700 "${CONF_DIR}"
    umask 077
    printf '%s\n' "${CHIAVE}" | python3 -c 'import json,sys; json.dump({"url": sys.argv[1].rstrip("/"), "chiave": sys.stdin.readline().strip()}, open(sys.argv[2], "w"))' \
      "${URL}" "${CONF}.tmp"
    chmod 0600 "${CONF}.tmp"
    mv "${CONF}.tmp" "${CONF}"
    echo "dapxrepl-ui: chiave salvata in ${CONF} (0600)"
    ;;
  attiva)
    URL="${2:-}"
    [[ "${URL}" =~ ${RE_URL} ]] || { echo "uso: $0 attiva https://<host>[:porta]" >&2; exit 2; }
    [ "$(id -u)" = 0 ] && command -v pveversion >/dev/null || { echo "serve root su un nodo Proxmox" >&2; exit 1; }
    install -d -m 0755 "${DEST}"
    VM=no
    [ -s "${CONF}" ] && VM=si
    MODELLO="${SRC}/${JS_NOME}"
    # Rilanciato da /opt/dapxrepl-ui: il JS lì è già compilato, si riparte dal modello.
    [ "${SRC}" = "${DEST}" ] && MODELLO="${DEST}/${JS_NOME}.modello"
    sed -e "s#__DAPXREPL_URL__#${URL}#" -e "s#__PANNELLI_VM__#${VM}#" "${MODELLO}" > "${DEST}/${JS_NOME}.nuovo"
    if [ "${SRC}" != "${DEST}" ]; then
      install -m 0755 "${SRC}/installa-ui.sh" "${DEST}/installa-ui.sh"
      install -m 0644 "${SRC}/${JS_NOME}" "${DEST}/${JS_NOME}.modello"
      [ -f "${SRC}/pannello_server.py" ] && install -m 0644 "${SRC}/pannello_server.py" "${DEST}/pannello_server.py"
    fi
    mv "${DEST}/${JS_NOME}.nuovo" "${DEST}/${JS_NOME}"
    copia_js
    metti_riga
    cat > "${APT_HOOK}" <<EOF
// DA-PXREPL: rimette le voci nella UI dopo un aggiornamento di pve-manager.
DPkg::Post-Invoke { "[ -x ${DEST}/installa-ui.sh ] && ${DEST}/installa-ui.sh solo-template || true"; };
EOF
    if [ "${VM}" = si ]; then
      scrivi_unita
      systemctl daemon-reload
      systemctl enable --quiet dapxrepl-ui.service
      systemctl restart dapxrepl-ui.service
      sleep 2
      systemctl is-active --quiet dapxrepl-ui.service || { echo "dapxrepl-ui: il servizio non è partito: journalctl -u dapxrepl-ui" >&2; exit 1; }
      echo "dapxrepl-ui: pannelli sulla VM accesi, servizio su :8009"
    fi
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
    if [ -f /etc/systemd/system/dapxrepl-ui.service ]; then
      systemctl disable --now --quiet dapxrepl-ui.service || true
      rm -f /etc/systemd/system/dapxrepl-ui.service
      systemctl daemon-reload
    fi
    rm -f /usr/share/pve-manager/js/dapxrepl-ui.js /etc/apt/apt.conf.d/80dapxrepl-ui
    rm -rf /opt/dapxrepl-ui /etc/dapxrepl-ui
    echo "dapxrepl-ui: tolto"
    ;;
  *) echo "uso: $0 chiave <url>|attiva <url>|solo-template|disattiva" >&2; exit 2 ;;
esac
