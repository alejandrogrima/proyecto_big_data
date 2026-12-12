"""Diagnósticos que justifican las decisiones de zona horaria y de ciclo diario.

Documento de propuestas:
  - Hora del servidor: «hora del pico medio de UV por mes: debería caer hacia las 12-13 h
    locales. Si salta una hora en primavera y otoño, el servidor tiene horario de verano.»
  - Ciclo de temperatura invertido: «comparar el perfil diario de temperatura desplazado
    12 h con el del UV»; si encaja se puede corregir, si no se marca y se documenta.

Las funciones puras (peak_hour, dst_suspected, best_shift) se prueban sin base de datos;
`run_diagnostics` las alimenta con agregados de stg_readings y guarda el resultado en
meta.diagnostics para el informe de calidad.
"""
import math

from .catalog import DOCUMENT, document_rule

document_rule(
    "R-READ-09", "readings", "Ciclo diario de temperatura/humedad invertido respecto al UV",
    "Temperatura máxima a las 2:00 y mínima a las 14:00, correlación temperatura-UV = -0,68 (Fase 1, Consistencia; doc. F2: error AM/PM)",
    "src/transform/diagnostics.py::best_shift (diagnóstico; el dato NO se modifica)")


# Signo esperado de la correlación con el UV si el dato es correcto: la temperatura sube con el UV;
# la humedad, al revés (máxima de noche). Se multiplica el perfil por el signo antes de comparar,
# así que las correlaciones guardadas ya van orientadas: positiva = encaja con lo esperado.
EXPECTED_SIGN = {"temperature_c": 1, "humidity_pct": -1}


def peak_hour(profile):
    """profile: {hora: valor}. Hora del máximo."""
    return max(profile, key=lambda h: profile[h])


def dst_suspected(monthly_peaks):
    """monthly_peaks: {'2024-03': hora_pico, ...}. Sospecha de horario de verano si el pico
    no es constante a lo largo del año (salta una hora entre meses de invierno y verano)."""
    return len(set(monthly_peaks.values())) > 1


def _corr(x, y):
    n = len(x)
    mx, my = sum(x) / n, sum(y) / n
    sx = math.sqrt(sum((a - mx) ** 2 for a in x))
    sy = math.sqrt(sum((b - my) ** 2 for b in y))
    if sx == 0 or sy == 0:
        return 0.0
    return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (sx * sy)


def shift_correlation(profile_a, profile_uv, shift):
    """Correlación entre el perfil diario de `profile_a` desplazado `shift` horas y el del UV."""
    hours = sorted(profile_uv)
    a = [profile_a[h] for h in hours]
    uv = [profile_uv[h] for h in hours]
    n = len(hours)
    return _corr([a[(i + shift) % n] for i in range(n)], uv)


def best_shift(profile_a, profile_uv):
    """Desfase (0-23 h) que maximiza la correlación con el UV. Devuelve (shift, corr_con_shift, corr_sin_shift)."""
    n = len(profile_uv)
    best = max(range(n), key=lambda s: shift_correlation(profile_a, profile_uv, s))
    return best, shift_correlation(profile_a, profile_uv, best), shift_correlation(profile_a, profile_uv, 0)


def fits_12h_shift(profile_a, profile_uv, min_corr=0.5):
    """¿Encaja la hipótesis del documento (error AM/PM = desfase de 12 h)?
    Encaja si, sin desplazar, la correlación es negativa y con 12 h pasa a ser claramente positiva."""
    c0 = shift_correlation(profile_a, profile_uv, 0)
    c12 = shift_correlation(profile_a, profile_uv, 12)
    return c0 < 0 < min_corr <= c12, c0, c12


def run_diagnostics(store, cfg, run_id, log):
    """Calcula los dos diagnósticos sobre stg_readings y los guarda en meta.diagnostics."""
    tz = cfg["time"]["source_timezone"]
    monthly = store.uv_profile_by_month(tz)           # {'YYYY-MM': {hora: uv_medio}}
    peaks = {m: peak_hour(p) for m, p in monthly.items() if len(p) == 24}   # solo meses con datos en las 24 horas
    skipped = sorted(m for m, p in monthly.items() if len(p) != 24)
    tz_result = {"source_timezone": tz, "months": len(peaks),
                 "peak_hours_found": sorted(set(peaks.values())),
                 "dst_suspected": dst_suspected(peaks) if peaks else None,
                 "months_skipped": skipped}
    store.save_diagnostic(run_id, "timezone_uv_peak", tz_result)
    log.info("Diagnóstico zona horaria: pico UV a las %s h (hora local) en %s meses · ¿horario de verano? %s"
             " · meses descartados por incompletos: %s",
             tz_result["peak_hours_found"], tz_result["months"], tz_result["dst_suspected"],
             ", ".join(skipped) or "ninguno")

    prof = store.daily_profile(cfg["time"]["local_timezone"])   # {'temperature_c': {h: v}, 'humidity_pct': ..., 'uv_index': ...}
    if not prof.get("uv_index"):
        return {"timezone": tz_result, "cycle": None}
    cycle = {}
    for var, sign in EXPECTED_SIGN.items():
        if prof.get(var):
            oriented = {h: sign * v for h, v in prof[var].items()}
            shift, corr_best, _ = best_shift(oriented, prof["uv_index"])
            fits, c0, c12 = fits_12h_shift(oriented, prof["uv_index"])
            cycle[var] = {"fits_12h_shift": fits, "corr_without_shift": round(c0, 3),
                          "corr_with_12h_shift": round(c12, 3), "best_shift_hours": shift,
                          "corr_with_best_shift": round(corr_best, 3),
                          "expected_corr_with_uv": "positiva" if sign > 0 else "negativa",
                          "peak_hour": peak_hour(prof[var])}       # pico del dato original, sin orientar
    cycle["uv_peak_hour"] = peak_hour(prof["uv_index"])
    store.save_diagnostic(run_id, "temperature_cycle_vs_uv", cycle)
    log.info("Diagnóstico ciclo diario: %s", cycle)
    return {"timezone": tz_result, "cycle": cycle}
