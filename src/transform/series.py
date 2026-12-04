"""Día duplicado de lecturas: quedarse con la serie coherente.

Entre el 30/10/2026 23:00 y el 31/10/2026 23:00 cada estación tiene DOS lecturas
(ids y valores distintos) para cada instante: son dos series superpuestas.
Decisión del documento de propuestas: «quedarse con la serie coherente con el día
anterior y el siguiente; la otra va a cuarentena», comprobando la continuidad de
los valores en los bordes del día.

Cómo se hace sin saber qué fila pertenece a qué serie (no hay ningún campo que lo diga):
  1. Programación dinámica: en cada instante hay 2 candidatos; se reparten en dos
     cadenas de forma que cada una sea lo más suave posible (suma de distancias
     entre instantes consecutivos de la MISMA cadena).
  2. Se compara cada cadena con la última lectura limpia anterior y la primera
     posterior (las que no están duplicadas). Gana la que encaja mejor en los
     bordes; la otra va a cuarentena.
  3. La confianza (margin) = diferencia relativa entre los costes de borde.
     Cerca de 0 significa que las dos series encajan igual de bien/mal.
"""
import math


def distance(a, b, scales):
    """Distancia normalizada entre dos lecturas (solo variables presentes en las dos)."""
    s = 0.0
    for k, sc in scales.items():
        x, y = a.get(k), b.get(k)
        if x is None or y is None:
            continue
        s += ((x - y) / sc) ** 2
    return math.sqrt(s)


def _split_chains(steps, scales):
    n = len(steps)
    inf = float("inf")
    cost, back = [[0.0, 0.0]], [[0, 0]]
    for i in range(1, n):
        ci, bi = [inf, inf], [0, 0]
        for t in (0, 1):
            a_new, b_new = steps[i][t], steps[i][1 - t]
            for s in (0, 1):
                c = (cost[i - 1][s] + distance(steps[i - 1][s], a_new, scales)
                     + distance(steps[i - 1][1 - s], b_new, scales))
                if c < ci[t]:
                    ci[t], bi[t] = c, s
        cost.append(ci)
        back.append(bi)
    t = 0 if cost[-1][0] <= cost[-1][1] else 1
    states = [0] * n
    for i in range(n - 1, -1, -1):
        states[i] = t
        if i > 0:
            t = back[i][t]
    chain_a = [steps[i][states[i]] for i in range(n)]
    chain_b = [steps[i][1 - states[i]] for i in range(n)]
    return chain_a, chain_b


def _boundary_cost(chain, prev_ref, next_ref, scales):
    c = 0.0
    if prev_ref is not None:
        c += distance(prev_ref, chain[0], scales)
    if next_ref is not None:
        c += distance(chain[-1], next_ref, scales)
    return c


def pick_series(steps, prev_ref, next_ref, scales):
    """steps: lista de [cand0, cand1] (exactamente 2 por instante, ordenados por id).

    Devuelve (lista de la fila elegida por instante, margin).
    """
    chain_a, chain_b = _split_chains(steps, scales)
    ca = _boundary_cost(chain_a, prev_ref, next_ref, scales)
    cb = _boundary_cost(chain_b, prev_ref, next_ref, scales)
    chosen = chain_a if ca <= cb else chain_b
    top = max(ca, cb)
    margin = abs(ca - cb) / top if top > 0 else 0.0
    return chosen, margin


def resolve_run(steps, prev_ref, next_ref, scales):
    """Resuelve un tramo continuo de instantes duplicados.

    steps: lista (un elemento por instante) de listas de candidatos (>= 2).
    Devuelve (fila elegida por instante, confianza mínima).
    Instantes con 3 o más candidatos (raro): se elige el más cercano a la última fila elegida.
    """
    chosen = [None] * len(steps)
    margins = []
    last = prev_ref
    i = 0
    while i < len(steps):
        if len(steps[i]) == 2:
            j = i
            while j < len(steps) and len(steps[j]) == 2:
                j += 1
            seg_chosen, margin = pick_series(steps[i:j], last, next_ref if j == len(steps) else None, scales)
            chosen[i:j] = seg_chosen
            margins.append(margin)
            last = chosen[j - 1]
            i = j
        else:
            cands = steps[i]
            pick = cands[0] if last is None else min(cands, key=lambda c: distance(last, c, scales))
            chosen[i] = pick
            margins.append(0.0)
            last = pick
            i += 1
    return chosen, min(margins) if margins else 1.0
