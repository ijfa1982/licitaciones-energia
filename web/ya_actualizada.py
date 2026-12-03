"""Dice si la web ya se actualizó hoy (hora de Madrid), para no repetir el trabajo ni las alertas.

El trabajo se lanza a la vez desde AWS (a hora fija) y desde el cron de GitHub (que llega con horas
de retraso): el segundo en llegar no debe volver a calcular "nuevas hoy" ni reenviar correos.
Escribe hecho=true|false en GITHUB_OUTPUT.
"""
from __future__ import annotations

import os
from datetime import datetime

from src.main import MADRID
from src.parser import parse_iso
from web.generar_datos import _leer_json
from web.verticales import VERTICALES, url_vertical


def actualizada_hoy(ahora: datetime, leer=_leer_json) -> bool:
    hoy = ahora.astimezone(MADRID).date()
    for clave in VERTICALES:
        datos = leer(f"{url_vertical(clave)}/data/datos.json") or {}
        fecha = parse_iso(datos.get("actualizado"))
        if not fecha or fecha.astimezone(MADRID).date() != hoy:
            return False
    return True


# El cron de GitHub de un día puede llegar pasada la medianoche: antes de esta hora se deja paso
# al disparo de AWS de las 07:00, para que las alertas lleven lo publicado esa mañana.
HORA_MINIMA_RESPALDO = 8


def debe_saltarse(ahora: datetime, evento: str, leer=_leer_json) -> bool:
    if evento == "schedule" and ahora.astimezone(MADRID).hour < HORA_MINIMA_RESPALDO:
        return True
    return actualizada_hoy(ahora, leer)


def main() -> None:
    from datetime import timezone
    hecho = debe_saltarse(datetime.now(timezone.utc), os.environ.get("GITHUB_EVENT_NAME", ""))
    print("Se salta: ya actualizada hoy o es pronto para el respaldo." if hecho else "Toca actualizar la web.")
    salida = os.environ.get("GITHUB_OUTPUT")
    if salida:
        with open(salida, "a", encoding="utf-8") as f:
            f.write(f"hecho={'true' if hecho else 'false'}\n")


if __name__ == "__main__":
    main()
