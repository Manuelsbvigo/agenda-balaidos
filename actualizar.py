from datetime import datetime, date, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from urllib.parse import urljoin
import json, re, unicodedata
import requests
from bs4 import BeautifulSoup

ROOT = 'https://www.laliga.com/'
TODAY = datetime.now(ZoneInfo('Europe/Madrid')).date()
START = TODAY.replace(day=1)
NEXT = (START + timedelta(days=32)).replace(day=1)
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
    data = get('https://api.open-meteo.com/v1/forecast', params={
        'latitude': 42.2118, 'longitude': -8.7398, 'timezone': 'Europe/Madrid',
        'forecast_days': 10, 'daily': 'weather_code,temperature_2m_min,temperature_2m_max,precipitation_probability_max,precipitation_sum'}).json()['daily']
    return {d: {'code': data['weather_code'][i], 'min': data['temperature_2m_min'][i],
                'max': data['temperature_2m_max'][i], 'prob': data['precipitation_probability_max'][i],
                'rain': data['precipitation_sum'][i]} for i, d in enumerate(data['time'])}

def main():
    old = json.loads(PATH.read_text(encoding='utf-8')) if PATH.exists() else {}
    matches, warnings = [], []
    for slug, team in TEAMS.items():
        try:
            candidates = {m['url']: m for kind in ('proximos-partidos', 'resultados') for m in rows(slug, kind)}
            for m in candidates.values():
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
            matches.extend(m for m in old.get('matches', []) if m['team'] == team and in_window(m['date']))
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
