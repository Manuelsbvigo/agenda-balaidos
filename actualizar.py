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
    r = SESSION.get(url, timeout=kwargs.pop('timeout', 30), **kwargs)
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

CLUB_NEWS = 'https://rccelta.es/categorias-actualidad-club/celtismo/'
MONTHS = dict(zip('enero febrero marzo abril mayo junio julio agosto septiembre octubre noviembre diciembre'.split(), range(1, 13)))

def rival_key(s):
    s = norm(s)
    return ' '.join(x for x in re.findall(r'[a-z0-9]+', s) if x not in {'rc','cd','cf','fc','rcd','ud','sd','sc','real','club','de','a','la'})

def fixture_key(m):
    return m['team'], rival_key(m['opponent'])

def club_backup(known):
    # The club publishes ticket announcements in server-rendered news articles.
    # Only accept a kickoff explicitly tied to a game at Abanca Balaidos.
    page = soup(CLUB_NEWS)
    links = list(dict.fromkeys(urljoin(CLUB_NEWS, a['href']) for a in page.select('h2 a[href*="/club/actualidad/"]')
                              if re.search(r'entrada|horario|partido|derbi', norm(a.get_text(' ', strip=True)))))
    if not links:
        raise ValueError('No se encontraron anuncios deportivos del club')
    found = {}
    for url in links[:10]:
        if not url.startswith('https://rccelta.es/club/actualidad/'):
            continue
        try:
            article = soup(url)
            paragraphs = article.select('.entry-content p')[:3]
            if not paragraphs:
                continue
            body = ' '.join(p.get_text(' ', strip=True) for p in paragraphs)
            t = norm(body)
            if 'abanca balaidos' not in t or not re.search(r'\b(recibira|reencontraran en abanca balaidos|acogera)\b', t):
                continue
            # Only use a date immediately followed by the kickoff time, not ticket sale times.
            kickoff = re.search(r'\b(\d{1,2}) de (' + '|'.join(MONTHS) + r')(?: de (20\d{2}))?\s*,?\s*a las\s+(\d{1,2}:\d{2})\b', t)
            if not kickoff:
                continue
            d, month, year, clock = kickoff.groups()
            dates = [date(int(year), MONTHS[month], int(d))] if year else [date(y, MONTHS[month], int(d)) for y in {TODAY.year, NEXT.year}]
            day = next((v.isoformat() for v in dates if TODAY < v < END), None)
            if not day:
                continue
            team = 'Celta Fortuna' if 'celta fortuna' in t else 'Celta' if re.search(r'\bcelta\b', t) else None
            if not team:
                continue
            # Match the announced rival to the known fixtures if possible.
            rival = re.search(r'\brecibirá\s+a(?:l| la)?\s+(.+?)\s+(?:el próximo|el proximo|este|el día|el [a-z]+ \d)', body, re.I)
            if not rival:
                rival = re.search(r'\bel Celta(?: Fortuna)? y (?:el |la )?(.+?) se reencontrarán en Abanca Balaídos', body, re.I)
            if not rival:
                continue
            opponent = rival.group(1).strip(' ,')
            if not opponent or len(opponent) > 60:
                continue
            key = team, rival_key(opponent)
            previous = next((m for m in known if m['team'] == team and not m.get('finished') and (fixture_key(m) == key or (m['date'] == day and set(rival_key(m['opponent']).split()) <= set(key[1].split())))), None)
            competition = next((label for marker, label in [('laliga hypermotion','LALIGA HYPERMOTION'),('copa del rey','COPA DEL REY'),('europa league','UEFA EUROPA LEAGUE'),('laliga ea sports','LALIGA EA SPORTS')] if marker in t), None)
            if previous:
                opponent, competition = previous['opponent'], previous['competition']
                key = fixture_key(previous)
            found.setdefault(key, {'team':team,'opponent':opponent,'date':day,'time':clock.zfill(5),
                                    'competition':competition or 'Competición pendiente de verificar','url':url,'finished':False})
        except Exception as e:
            print('Error anuncio club', url, repr(e))
    return list(found.values())

RFEF_COMP = 'https://rfef.es/es/competiciones/primera-division'

def league_key(m):
    if m['team'] != 'Celta' or norm(m['competition']) != 'laliga ea sports':
        return None
    n = m.get('journey')
    if n is None:
        match = re.search(r'(?:-|(\?|&)journey=)(\d+)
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
    failed = set()
    known = list(old.get('matches', []))
    unverified = set()
    failed_fixtures = []
    for slug, team in TEAMS.items():
        try:
            candidates = {m['url']: m for kind in ('proximos-partidos', 'resultados') for m in rows(slug, kind)}
            known.extend(candidates.values())
            for m in candidates.values():
                if m['finished']:
                    continue
                try:
                    if venue(m):
                        matches.append(m)
                    else:
                        unverified.add(fixture_key(m))
                        warnings.append(f'{team} · {m["opponent"]} ({m["date"]}): sede Balaídos no verificada; excluido.')
                except Exception as e:
                    unverified.add(fixture_key(m))
                    failed_fixtures.append(m)
                    print('Error ficha', m['url'], repr(e))
                    warnings.append(f'{team} · {m["opponent"]}: no se pudo comprobar la sede; excluido.')
            print(team, len(candidates), 'candidatos en el periodo')
        except Exception as e:
            failed.add(team)
            print('Error calendario', team, repr(e))
            matches.extend(m for m in old.get('matches', []) if m['team'] == team and in_window(m['date']) and not m.get('finished'))
            warnings.append(f'No se pudo actualizar {team}; se conservan los últimos datos disponibles si existen.')
    try:
        backup = club_backup(known)
        print('Fuente independiente RC Celta:', len(backup), 'anuncios con fecha y sede verificadas')
        for m in backup:
            key = fixture_key(m)
            if m['team'] in failed or key in unverified:
                matches = [p for p in matches if fixture_key(p) != key]
                matches.append(m)
                warnings.append(f'{m["team"]} · {m["opponent"]}: datos recuperados del comunicado oficial del RC Celta.')
    except Exception as e:
        print('Error fuente secundaria RC Celta', repr(e))
        if failed or unverified:
            warnings.append('Fuente secundaria del RC Celta temporalmente no disponible.')
    # Reconcile the independent official league calendar with LaLiga.
    # Prefer the confirmed kickoff in LaLiga; RFEF fills missing fixtures.
    try:
        federation = rfef_league()
        print('Calendario RFEF Primera División:', len(federation), 'partidos pendientes en Balaídos')
        for f in federation:
            number = league_key(f)
            same = lambda p: league_key(p) == number or (p['team'] == 'Celta' and norm(p['competition']) == 'laliga ea sports' and fixture_key(p) == fixture_key(f))
            if 'Celta' not in failed and any(same(p) for p in matches) and not any(same(p) for p in failed_fixtures):
                continue
            candidate = next((p for p in reversed(known) if same(p) and p['url'].startswith(ROOT) and not p.get('finished')), None)
            if candidate and 'Celta' not in failed:
                f['opponent'] = candidate['opponent']
                if candidate['time']:
                    f['date'], f['time'] = candidate['date'], candidate['time']
            matches = [p for p in matches if not same(p)]
            matches.append(f)
            print('Recuperado por RFEF:', f['opponent'], f['date'], f['time'] or 'Horario pendiente')
            warnings = [w for w in warnings if not (w.startswith('Celta · ' + f['opponent']) and 'excluido' in w)]
    except Exception as e:
        print('Error calendario RFEF', repr(e))
        warnings.append('Calendario de respaldo RFEF temporalmente no disponible.')
    # A transient network failure must not erase a previously verified fixture.
    for m in failed_fixtures:
        n = league_key(m)
        same = lambda p: p['url'] == m['url'] or (n is not None and league_key(p) == n)
        if any(same(p) or (fixture_key(p) == fixture_key(m) and p['date'] == m['date']) for p in matches):
            continue
        previous = next((p for p in old.get('matches', []) if same(p) and not p.get('finished')), None)
        if previous:
            matches.append({**m, 'url':previous['url']})
            warnings = [w for w in warnings if not (w.startswith(m['team'] + ' · ' + m['opponent']) and 'excluido' in w)]
            warnings.append(f'{m["team"]} · {m["opponent"]}: conservada la sede previamente verificada, pendiente de nueva comprobación.')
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

, m['url'])
        n = int(match.group(2)) if match else None
    return n

def rfef_league():
    # Discover the competition and season from the official current-season page.
    # Only the match's own stadium, not the club's usual ground, is accepted.
    def page(url):
        return BeautifulSoup(get(url, timeout=15).text, 'html.parser')
    home = page(RFEF_COMP)
    link = home.select_one('a[href*="/es/resultados?competition="]')
    if not link:
        raise ValueError('RFEF: enlace de competición no encontrado')
    base = urljoin(RFEF_COMP, link['href'])
    if not base.startswith('https://rfef.es/es/resultados?'):
        raise ValueError('RFEF: enlace inesperado')
    calendar = page(base)
    options = calendar.select('select[name="journey"] option')
    if not options:
        raise ValueError('RFEF: calendario de jornadas no encontrado')
    found = []
    for opt in options:
        raw = opt.get('value', '')
        d = re.search(r'\b(\d{2}-\d{2}-\d{4})\b', opt.get_text(' ', strip=True))
        if not raw.isdigit() or not d:
            continue
        reference = datetime.strptime(d.group(1), '%d-%m-%Y').date()
        if not START - timedelta(days=4) <= reference < END + timedelta(days=4):
            continue
        url = base + '&journey=' + raw
        try:
            result = page(url)
            title = result.select_one('#results h3')
            if not title or not re.fullmatch(r'Jornada\s+' + raw, title.get_text(' ', strip=True)):
                raise ValueError('Jornada incorrecta')
            cards = result.select('#results > div.row.align-items-stretch')
            if not cards:
                raise ValueError('Sin partidos reconocibles')
            for card in cards:
                teams = card.select('img[alt]')
                if len(teams) != 2 or norm(teams[0]['alt']) not in {'rc celta de vigo', 'rc celta', 'celta'}:
                    continue
                marker = card.select_one('.fa-map-marker-alt')
                clock = card.select_one('.fa-clock')
                score = card.select_one('.text-lg')
                if not marker or not clock or not score:
                    continue
                if not re.fullmatch(r'(estadio\s+)?(abanca\s+)?balaidos', norm(marker.parent.parent.get_text(' ', strip=True))):
                    continue
                if score.get_text(' ', strip=True) != '-':
                    continue
                stamp = clock.parent.get_text(' ', strip=True)
                parsed = re.search(r'\b(\d{2}/\d{2}/\d{4})\b', stamp)
                if not parsed:
                    continue
                day = datetime.strptime(parsed.group(1), '%d/%m/%Y').date().isoformat()
                if not in_window(day):
                    continue
                hour = re.search(r'\b\d{2}:\d{2}\b', stamp)
                found.append({'team':'Celta','opponent':teams[1]['alt'],'date':day,
                              'time':hour.group() if hour else None,'competition':'LALIGA EA SPORTS',
                              'url':url,'journey':int(raw),'finished':False})
        except Exception as e:
            print('Error jornada RFEF', raw, repr(e))
    return found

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
    failed = set()
    known = list(old.get('matches', []))
    unverified = set()
    for slug, team in TEAMS.items():
        try:
            candidates = {m['url']: m for kind in ('proximos-partidos', 'resultados') for m in rows(slug, kind)}
            known.extend(candidates.values())
            for m in candidates.values():
                if m['finished']:
                    continue
                try:
                    if venue(m):
                        matches.append(m)
                    else:
                        warnings.append(f'{team} · {m["opponent"]} ({m["date"]}): sede Balaídos no verificada; excluido.')
                except Exception as e:
                    unverified.add(fixture_key(m))
                    print('Error ficha', m['url'], repr(e))
                    warnings.append(f'{team} · {m["opponent"]}: no se pudo comprobar la sede; excluido.')
            print(team, len(candidates), 'candidatos en el periodo')
        except Exception as e:
            failed.add(team)
            print('Error calendario', team, repr(e))
            matches.extend(m for m in old.get('matches', []) if m['team'] == team and in_window(m['date']) and not m.get('finished'))
            warnings.append(f'No se pudo actualizar {team}; se conservan los últimos datos disponibles si existen.')
    try:
        backup = club_backup(known)
        print('Fuente independiente RC Celta:', len(backup), 'anuncios con fecha y sede verificadas')
        for m in backup:
            key = fixture_key(m)
            if m['team'] in failed or key in unverified:
                matches = [p for p in matches if fixture_key(p) != key]
                matches.append(m)
                warnings.append(f'{m["team"]} · {m["opponent"]}: datos recuperados del comunicado oficial del RC Celta.')
    except Exception as e:
        print('Error fuente secundaria RC Celta', repr(e))
        if failed or unverified:
            warnings.append('Fuente secundaria del RC Celta temporalmente no disponible.')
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

