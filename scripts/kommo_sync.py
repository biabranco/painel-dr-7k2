#!/usr/bin/env python3
"""Atualiza os números do Kommo dentro do index.html (funil, origens e relatório da SDR).

Roda no GitHub Actions. Precisa do segredo KOMMO_TOKEN (token de longa duração do Kommo).
Só grava números agregados: nenhum nome, telefone ou mensagem vai para o site.
"""
import datetime as dt
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

BASE = 'https://curryjose303.kommo.com/api/v4'
TOKEN = os.environ.get('KOMMO_TOKEN', '').strip()
PIPE = 14677151
ETAPAS = {
    'kommo_entrada': 113405211, 'kommo_frio': 113844751, 'kommo_morno': 114265663, 'kommo_quente': 113841559,
    'kommo_agendada': 113405215, 'kommo_standby': 115210739, 'kommo_realizada': 113405219, 'kommo_cir_nao': 113405223,
    'kommo_cir_fechada': 113841235, 'kommo_desq': 114265671, 'kommo_cancelado': 114265675,
}
ATIVAS = ['kommo_entrada', 'kommo_frio', 'kommo_morno', 'kommo_quente', 'kommo_agendada', 'kommo_standby', 'kommo_realizada',
          'kommo_cir_nao', 'kommo_cir_fechada', 'kommo_cancelado']
ORIGENS = ['Formulário da página', 'WhatsApp direto', 'Brazilian Body', 'Meta Ads']
IGNORAR = {75885728}  # conversa interna (Thales), fora das contas
INICIO = dt.datetime(2026, 12, 1, tzinfo=dt.timezone(dt.timedelta(hours=-3)))
TZ = dt.timezone(dt.timedelta(hours=-3))
ARQ = sys.argv[1] if len(sys.argv) > 1 else 'index.html'


def get(path, params=''):
    url = BASE + path + ('?' + params if params else '')
    for tentativa in range(5):
        req = urllib.request.Request(url, headers={'Authorization': 'Bearer ' + TOKEN, 'Accept': 'application/json'})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                time.sleep(0.15)
                if r.status == 204:
                    return None
                body = r.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            if e.code == 204:
                return None
            if e.code == 429 or e.code >= 500:
                time.sleep(2 + tentativa * 2)
                continue
            raise
    raise RuntimeError('Kommo não respondeu: ' + path)


def paginas(path, params, chave):
    out = []
    for p in range(1, 400):
        j = get(path, params + '&limit=250&page=%d' % p if 'events' not in path else params + '&limit=100&page=%d' % p)
        if not j:
            break
        out += j.get('_embedded', {}).get(chave, [])
        if not j.get('_links', {}).get('next'):
            break
    return out


def local(ts):
    return dt.datetime.fromtimestamp(ts, TZ)


def dormindo(ts):
    h = local(ts).hour
    return h >= 23 or h < 7


def minutos_acordada(a, b):
    """Minutos entre a e b sem contar das 23h às 7h."""
    s, t = 0, a
    while t < b:
        if not dormindo(t):
            s += min(60, b - t)
        t += 60
    return s / 60


def categoria(ts):
    d = local(ts)
    if d.weekday() >= 5:
        return 'fds'
    return 'biz' if 9 <= d.hour < 18 else 'noite'


def mediana(v):
    v = sorted(v)
    return round(v[len(v) // 2]) if v else None


def main():
    if not TOKEN:
        sys.exit('Falta o segredo KOMMO_TOKEN no GitHub.')
    agora = dt.datetime.now(TZ)
    html = open(ARQ, encoding='utf-8').read()
    i = html.index('const D = ') + len('const D = ')
    j = html.index(';\nconst nf', i)
    D = json.loads(html[i:j])

    # ---- funil e origens ----
    leads, etapa_de = [], {}
    for chave, sid in ETAPAS.items():
        params = 'with=contacts&filter[statuses][0][pipeline_id]=%d&filter[statuses][0][status_id]=%d' % (PIPE, sid)
        if chave == 'kommo_desq':
            params = 'filter[statuses][0][pipeline_id]=%d&filter[statuses][0][status_id]=%d' % (PIPE, sid)
        ls = paginas('/leads', params, 'leads')
        for l in ls:
            etapa_de[l['id']] = chave
            if chave != 'kommo_desq':
                tags = [t['name'] for t in (l.get('_embedded', {}).get('tags') or [])]
                leads.append(dict(id=l['id'], etapa=chave, origem=next((o for o in ORIGENS if o in tags), 'Sem origem marcada')))
    cont = {k: sum(1 for v in etapa_de.values() if v == k) for k in ETAPAS}
    cont['kommo_total'] = sum(cont[k] for k in ATIVAS)
    for r in D['kpis']:
        if r['periodo'] == 'atual' and r['id'] in cont:
            r['valor'] = cont[r['id']]
    org = {}
    for l in leads:
        org[(l['etapa'], l['origem'])] = org.get((l['etapa'], l['origem']), 0) + 1
    D['origens'] = [dict(etapa=e, origem=o, leads=n) for (e, o), n in sorted(org.items(), key=lambda x: (x[0][0], -x[1]))]

    # ---- mensagens (relatório da SDR) ----
    ev = paginas('/events', 'filter[type][]=incoming_chat_message&filter[type][]=outgoing_chat_message&filter[created_at][from]=%d' % INICIO.timestamp(), 'events')
    conversas = {}
    for e in ev:
        if e.get('entity_type') == 'lead' and e.get('entity_id') in IGNORAR:
            continue
        va = (e.get('value_after') or [{}])[0].get('message') or {}
        k = va.get('talk_id') or ('%s%s' % (e.get('entity_type'), e.get('entity_id')))
        conversas.setdefault(k, []).append((e['type'][0], e['created_at'], e.get('entity_type'), e.get('entity_id')))
    pares, primeiras, pend, pend24 = [], [], 0, 0
    for k, arr in conversas.items():
        arr.sort(key=lambda x: x[1])
        lead = next((x[3] for x in arr if x[2] == 'lead'), None)
        if lead in IGNORAR:
            continue
        espera, primeira, achou = None, arr[0][0] == 'i', False
        for tipo, ts, _, _ in arr:
            if tipo == 'i':
                if espera is None:
                    espera = ts
            elif espera is not None:
                if ts - espera < 20:  # resposta automática
                    continue
                ef = minutos_acordada(espera, ts)
                pares.append(dict(t=espera, ef=ef, c=categoria(espera), dia=local(espera).strftime('%Y-%m-%d')))
                if primeira and not achou:
                    primeiras.append(ef)
                achou, espera = True, None
            else:
                achou = True
        if espera is not None and etapa_de.get(lead) in ('kommo_entrada', 'kommo_frio', 'kommo_morno', 'kommo_quente', 'kommo_agendada'):
            pend += 1
            if agora.timestamp() - espera > 86400:
                pend24 += 1
    por = lambda c: [p['ef'] for p in pares if p['c'] == c]
    biz, noite, fds = por('biz'), por('noite'), por('fds')
    val = dict(
        mediana_biz=mediana(biz), pct15_biz=round(100 * sum(1 for x in biz if x <= 15) / max(1, len(biz))),
        mediana_noite=mediana(noite), n_noite=len(noite), p60_noite=round(100 * sum(1 for x in noite if x <= 60) / max(1, len(noite))),
        mediana_fds=mediana(fds), n_fds=len(fds), mediana_fora=mediana(noite + fds), n_fora=len(noite + fds),
        mediana_primeira=mediana(primeiras), pend=pend, pend24=pend24, n_resp=len(pares))
    res = D['sdr']['resumo']
    for r in res:
        if r['id'] in val:
            r['valor'] = val[r['id']]
        if r['id'] == 'atualizado':
            r['texto'] = agora.strftime('%d/%m às %Hh%M') + ' (automático)'
    faixas = [(5, 'Até 5 min'), (15, '5 a 15 min'), (60, '15 min a 1 h'), (240, '1 a 4 h'), (1440, '4 a 24 h'), (10 ** 9, 'Mais de 24 h')]
    D['sdr']['faixas'] = [dict(faixa=l, respostas=sum(1 for p in pares if (faixas[n - 1][0] if n else -1) < p['ef'] <= m)) for n, (m, l) in enumerate(faixas)]
    dias = {}
    for tipo, ts, _, _ in (x for arr in conversas.values() for x in arr):
        d = local(ts).strftime('%Y-%m-%d')
        dias.setdefault(d, [0, 0])[0 if tipo == 'i' else 1] += 1
    D['sdr']['dias'] = []
    for d in sorted(dias):
        ps = [p['ef'] for p in pares if p['dia'] == d]
        D['sdr']['dias'].append(dict(data=d, recebidas=dias[d][0], enviadas=dias[d][1], respostas=len(ps), mediana_min=mediana(ps),
                                     pct_15=round(100 * sum(1 for x in ps if x <= 15) / len(ps)) if ps else None))
    # fins de semana: uma linha por sábado/domingo
    fdsd = {}
    for k, arr in conversas.items():
        lead = next((x[3] for x in arr if x[2] == 'lead'), None)
        por_dia = {}
        for tipo, ts, _, _ in arr:
            if tipo == 'i' and local(ts).weekday() >= 5:
                por_dia.setdefault(local(ts).strftime('%Y-%m-%d'), ts)
        for d, ts in por_dia.items():
            resp = next((x[1] for x in arr if x[0] == 'o' and x[1] - ts >= 20), None)
            fdsd.setdefault(d, []).append(dict(h=local(ts).hour, resp=resp, resp_fds=resp is not None and local(resp).weekday() >= 5,
                                               agendou=etapa_de.get(lead) == 'kommo_agendada'))
    D['sdr']['fds'] = []
    for d in sorted(fdsd):
        g = fdsd[d]
        seg = sorted(local(x['resp']).strftime('%H:%M') for x in g if x['resp'] and not x['resp_fds'])
        D['sdr']['fds'].append(dict(data=d, n=len(g), resp_dia=sum(x['resp_fds'] for x in g), sem=sum(1 for x in g if not x['resp']),
                                    manha=sum(1 for x in g if x['h'] < 12), tarde=sum(1 for x in g if 12 <= x['h'] < 18), noite=sum(1 for x in g if x['h'] >= 18),
                                    seg_de=seg[0] if seg else None, seg_ate=seg[-1] if seg else None, agendou=sum(x['agendou'] for x in g)))

    novo = html[:i] + json.dumps(D, ensure_ascii=False) + html[j:]
    hoje = agora.strftime('%d/%m')
    novo = re.sub(r'foto de \d\d/\d\d às \d+h\d*', 'foto de %s às %s' % (hoje, agora.strftime('%Hh%M')), novo)
    if novo != html:
        open(ARQ, 'w', encoding='utf-8').write(novo)
        print('atualizado', cont['kommo_total'], 'leads ativos,', len(pares), 'respostas')
    else:
        print('sem mudanças')


if __name__ == '__main__':
    main()
