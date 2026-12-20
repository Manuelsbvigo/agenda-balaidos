from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urljoin
import json, re, unicodedata
import requests
from bs4 import BeautifulSoup

ROOT = 'https://www.laliga.com/'
TODAY = datetime.now(ZoneInfo('Europe/Madrid')).date()
START = TODAY
NEXT = (TODAY.replace(day=1) + timedelta(days=32)).replace(day=1)
END = (NEXT + timedelta(days=32)).replace(day=1)
PATH = Path('agenda.json')
TEAMS = {'rc-celta': 'Celta', 'rc-celta-b': 'Celta Fortuna'}
SESSION = requests.Session()
SESSION.headers.update({'User-Agent': 'AgendaBalaidos/1.0 (public fixture calendar)', 'Accept-Language': 'es-ES,es;q=0.9'})

def get(url, **kwargs):
    r = SESSION.get(url, timeout=30, **kwargs)
    r.raise_for_status()
    return r

def soup(url):
    return BeautifulSoup(get(url).text, 'html.parser')

def norm(s):
    return ''.join(x for x in unicodedata.normalize('NFD', s.lower()) if unicodedata.category(x) != 'Mn').strip()

def in_window(value):
    return START.isoformat() <= value < END.isoformat()

def rows(slug, kind):
    url = urljoin(ROOT, f'clubes/{slug}/{kind}')
    page = soup(url)
    parsed = 0
    candidates = []
    for row in page.select('tr'):
        cells = row.find_all('td', recursive=False)
        if len(cells) < 4:
            continue
        d = re.search(r'\b(\d{2}\.\d{2}\.\d{4})\b', cells[0].get_text(' ', strip=True))
        if not d:
            continue
        links = cells[2].select('a[href*="/clubes/"]')
        if len(links) < 2:
            continue
        parsed += 1
        day = datetime.strptime(d.group(1), '%d.%m.%Y').date().isoformat()
        if not in_window(day) or f'/clubes/{slug}/' not in links[0].get('href', ''):
            continue
        matchlink = row.select_one('a[href*="/partido/"]')
        if not matchlink:
            raise ValueError(f'Sin ficha de partido: {slug} {day}')
        opponent = links[1].get_text(' ', strip=True)
        clock = re.search(r'\b\d{2}:\d{2}\b', cells[1].get_text(' ', strip=True))
        candidates.append({'team': TEAMS[slug], 'opponent': opponent, 'date': day,
                           'time': clock.group() if clock else None,
                           'competition': cells[3].get_text(' ', strip=True),
                           'url': urljoin(ROOT, matchlink['href']), 'finished': kind == 'resultados'})
    if not parsed:
        raise ValueError(f'No se encontraron filas reconocibles: {url}')
    return candidates

def venue(match):
    page = soup(match['url'])
    # Match pages show the stadium separately as a paragraph, not a club profile.
    for p in page.select('p'):
        t = norm(p.get_text(' ', strip=True))
        if re.fullmatch(r'(estadio\s+)?(abanca\s+)?balaidos', t):
            return True
    return False

def weather():
    # Fetch one extra day to obtain the preceding-hour precipitation at
    # midnight ending the tenth day. Only ten calendar days are published.
    h = get('https://api.open-meteo.com/v1/forecast', params={
        'latitude': 42.2118, 'longitude': -8.7398, 'timezone': 'Europe/Madrid',
        'timeformat': 'unixtime', 'forecast_days': 11,
        'hourly': 'weather_code,temperature_2m,precipitation_probability,precipitation'}).json()['hourly']
    tz = ZoneInfo('Europe/Madrid')
    by_time = {int(t): i for i, t in enumerate(h['time'])}
    def values(field, timestamps):
        if not timestamps or any(t not in by_time for t in timestamps):
            return None
        vals = [h[field][by_time[t]] for t in timestamps]
        return vals if all(v is not None for v in vals) else None

    def aggregate(day, begin, end):
        midnight = datetime.combine(day, datetime.min.time(), tzinfo=tz)
        start = int((midnight + timedelta(hours=begin)).timestamp())
        stop = int((midnight + timedelta(hours=end)).timestamp())
        # Temperature is instantaneous; precipitation is the preceding hour.
        instant = list(range(start, stop, 3600))
        preceding = list(range(start + 3600, stop + 1, 3600))
        temp = values('temperature_2m', instant)
        codes = values('weather_code', preceding)
        prob = values('precipitation_probability', preceding)
        rain = values('precipitation', preceding)
        return {'code': max(codes) if codes is not None else None,
                'min': min(temp) if temp is not None else None,
                'max': max(temp) if temp is not None else None,
                'prob': max(prob) if prob is not None else None,
                'rain': round(sum(rain), 2) if rain is not None else None}

    result = {}
    for offset in range(10):
        day = TODAY + timedelta(days=offset)
        daily = aggregate(day, 0, 24)
        daily['bands'] = [
            {'start': begin, 'end': end, **aggregate(day, begin, end)}
            for begin, end in [(0, 9), (9, 15), (15, 17), (17, 21), (21, 24)]
        ]
        if any(b['rain'] is None or b['prob'] is None for b in daily['bands']):
            print(f'Previsión horaria parcialmente incompleta: {day}')
        result[day.isoformat()] = daily
    return result

def main():
    old = json.loads(PATH.read_text(encoding='utf-8')) if PATH.exists() else {}
    matches, warnings = [], []
    for slug, team in TEAMS.items():
        try:
            candidates = {m['url']: m for kind in ('proximos-partidos', 'resultados') for m in rows(slug, kind)}
            for m in candidates.values():
                if m['finished']:
                    continue
                try:
                    if venue(m):
                        matches.append(m)
                    else:
                        warnings.append(f'{team} · {m["opponent"]} ({m["date"]}): sede Balaídos no verificada; excluido.')
                except Exception as e:
                    print('Error ficha', m['url'], repr(e))
                    warnings.append(f'{team} · {m["opponent"]}: no se pudo comprobar la sede; excluido.')
            print(team, len(candidates), 'candidatos en el periodo')
        except Exception as e:
            print('Error calendario', team, repr(e))
            matches.extend(m for m in old.get('matches', []) if m['team'] == team and in_window(m['date']) and not m.get('finished'))
            warnings.append(f'No se pudo actualizar {team}; se conservan los últimos datos disponibles si existen.')
    try:
        forecast = weather()
        if len(forecast) != 10: raise ValueError('Previsión incompleta')
    except Exception as e:
        print('Error meteorología', repr(e))
        forecast = {}
        warnings.append('Previsión meteorológica temporalmente no disponible.')
    result = {'updated': datetime.now(ZoneInfo('Europe/Madrid')).isoformat(),
              'matches': sorted(matches, key=lambda x: (x['date'], x['time'] or '', x['team'])),
              'weather': forecast, 'warnings': warnings}
    PATH.write_text(json.dumps(result, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')
    print(len(matches), 'partidos verificados;', len(forecast), 'días de previsión;', len(warnings), 'avisos')

if __name__ == '__main__':
    main()

