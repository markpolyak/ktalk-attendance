#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Извлекает список участников встречи из окна приложения «Толк» и пишет CSV.

Порядок работы:
  1. Открыть в «Толке» карточку нужной встречи (Meetings → выбрать встречу).
  2. Запустить этот скрипт. Список участников он откроет сам.

Текст берётся из UI-дерева macOS Accessibility, а не распознаванием с экрана,
поэтому ФИО и номера ISU извлекаются точно.
"""

import argparse
import csv
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import date

TOOLS = os.path.dirname(os.path.abspath(__file__))
BIN = os.path.join(TOOLS, 'ktalk_axdump')
OVERRIDES = os.path.join(TOOLS, 'name_overrides.csv')
SRC = os.path.join(TOOLS, 'ktalk_axdump.swift')
DEFAULT_OUTDIR = os.path.join(TOOLS, 'output')

MONTHS_EN = {m: i for i, m in enumerate(
    ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'], 1)}
MONTHS_RU = {m: i for i, m in enumerate(
    ['январ', 'феврал', 'март', 'апрел', 'ма', 'июн', 'июл', 'август', 'сентябр',
     'октябр', 'ноябр', 'декабр'], 1)}

# Строка вида «123456 R3301»: номер ISU и учебная группа.
RE_ISU = re.compile(r'^(\d{4,8})\s+([A-Za-zА-Яа-я]\d{3,4}[A-Za-zА-Яа-я0-9]*)$')
RE_DATE_EN = re.compile(r'([A-Z][a-z]+),?\s+([A-Z][a-z]{2})[a-z]*\.?\s+(\d{1,2}),?\s+(\d{4})')
RE_DATE_RU = re.compile(r'(\d{1,2})\s+([а-яё]+)\s+(\d{4})')
RE_TIME = re.compile(r'^\d{1,2}:\d{2}\s*[—–-]\s*\d{1,2}:\d{2}$')


def die(msg, code=1):
    print(f'Ошибка: {msg}', file=sys.stderr)
    sys.exit(code)


def ensure_binary():
    if os.path.exists(BIN) and os.path.getmtime(BIN) >= os.path.getmtime(SRC):
        return
    if not os.path.exists(SRC):
        die(f'нет исходника {SRC}')
    print('Собираю ktalk_axdump…')
    r = subprocess.run(['swiftc', '-O', SRC, '-o', BIN], capture_output=True, text=True)
    if r.returncode != 0:
        die(f'не удалось собрать утилиту:\n{r.stderr}')


def dump(press=True):
    cmd = [BIN] + (['--press'] if press else [])
    r = subprocess.run(cmd, capture_output=True, text=True)
    if r.returncode != 0:
        hints = {
            2: 'Разрешите Accessibility приложению, из которого запускается скрипт:\n'
               '  System Settings → Privacy & Security → Accessibility',
            3: 'Запустите приложение «Толк».',
            4: 'Разверните окно «Толк» и откройте карточку встречи.',
            5: 'В карточке встречи кликните по строке с аватарками участников,\n'
               'чтобы открылся список, и запустите скрипт снова.',
            6: 'Не удалось определить область списка участников.',
        }
        die((r.stderr.strip() or 'дамп не удался') + '\n' + hints.get(r.returncode, ''), r.returncode)
    frames, cur = [], []
    for line in r.stdout.split('\n'):
        if line.startswith('=== FRAME ==='):
            if cur:
                frames.append(cur)
            cur = []
            continue
        parts = line.split('\t')
        if len(parts) >= 3:
            cur.append((parts[0], parts[1], parts[2]))
    if cur:
        frames.append(cur)
    if not frames:
        die('приложение не вернуло содержимое окна.', 4)
    return frames


def strip_heading(text):
    """Убирает служебный префикс уровня заголовка: «3 | Название» → «Название»."""
    return re.sub(r'^\d+\s*\|\s*', '', text).strip()


def parse_meeting(rows):
    """Название, дата и время встречи из шапки карточки."""
    title, mdate, mtime = None, None, None
    for _, role, text in rows:
        if role == 'AXHeading' and title is None:
            t = strip_heading(text)
            if t and 'Participants' not in t and 'Участник' not in t:
                title = t
        if role == 'AXStaticText':
            t = text.strip()
            if mdate is None:
                m = RE_DATE_EN.search(t)
                if m and m.group(2).lower() in MONTHS_EN:
                    mdate = date(int(m.group(4)), MONTHS_EN[m.group(2).lower()], int(m.group(3)))
                else:
                    m = RE_DATE_RU.search(t.lower())
                    if m:
                        for stem, num in MONTHS_RU.items():
                            if m.group(2).startswith(stem):
                                mdate = date(int(m.group(3)), num, int(m.group(1)))
                                break
            if mtime is None and RE_TIME.match(t):
                mtime = t
    return title, mdate, mtime


def parse_participants(frames):
    """Участники из всех кадров прокрутки.

    Имя приходит как AXLink, следом — строка «ISU группа». Список виртуализирован,
    поэтому один кадр содержит лишь видимую часть; кадры склеиваем.
    """
    full, nameless = {}, set()
    seen_heading = False
    for rows in frames:
        start = next((i for i, (_, role, text) in enumerate(rows)
                      if role == 'AXHeading' and ('Participants' in text or 'Участник' in text)), None)
        if start is None:
            continue
        seen_heading = True
        cur = None
        for _, role, text in rows[start:]:
            if role == 'AXLink':
                cur = {'name': text.strip(), 'isu': '', 'group': ''}
            elif role == 'AXStaticText' and cur is not None and not cur['isu']:
                m = RE_ISU.match(text.strip())
                if m:
                    cur['isu'], cur['group'] = m.group(1), m.group(2)
                    full[(cur['name'], cur['isu'])] = dict(cur)
                    cur = None
            if cur is not None and cur['name']:
                nameless.add(cur['name'])
    if not seen_heading:
        die('список участников не найден.\n'
            'В карточке встречи кликните по строке с аватарками участников,\n'
            'чтобы открылся список, и запустите скрипт снова.', 5)
    known = {name for name, _ in full}
    others = [{'name': n, 'isu': '', 'group': ''} for n in sorted(nameless - known)]
    return list(full.values()), others


def load_overrides():
    """Ручные исправления порядка «Фамилия Имя», по номеру ISU."""
    if not os.path.exists(OVERRIDES):
        return {}
    out = {}
    with open(OVERRIDES, encoding='utf-8-sig', newline='') as f:
        for row in csv.reader(f):
            if len(row) >= 2 and row[0].strip().isdigit():
                out[row[0].strip()] = row[1].strip()
    return out


def surname_first(name):
    """«Имя Фамилия» → «Фамилия Имя».

    «Толк» отдаёт имя первым. Фамилией считаем последнее слово: для записей из
    двух слов это всегда верно, для более длинных (составные имена, двойные
    фамилии) порядок стоит проверить глазами — такие записи скрипт называет
    отдельно при запуске.
    """
    parts = name.split()
    if len(parts) < 2:
        return name
    return ' '.join([parts[-1]] + parts[:-1])


def surname_key(name):
    parts = name.split()
    return (parts[-1].lower(), name.lower()) if parts else ('', '')


def main():
    ap = argparse.ArgumentParser(description='Список участников встречи «Толк» → CSV')
    ap.add_argument('--outdir', default=DEFAULT_OUTDIR, help='куда сохранить (по умолчанию: output/ рядом со скриптом)')
    ap.add_argument('--prefix', default='Посещаемость', help='префикс имени файла')
    ap.add_argument('--force', action='store_true', help='перезаписать существующий файл')
    ap.add_argument('--print', dest='only_print', action='store_true', help='только показать список, не сохранять')
    ap.add_argument('--no-press', action='store_true', help='не открывать список участников самому')
    args = ap.parse_args()

    ensure_binary()
    frames = dump(press=not args.no_press)
    title, mdate, mtime = parse_meeting(frames[0])
    people, others = parse_participants(frames)

    students = sorted(people, key=lambda p: surname_key(p['name']))
    overrides = load_overrides()

    def swapped(p):
        return overrides.get(p['isu']) or surname_first(p['name'])
    if not students:
        die('участники с номерами ISU не найдены — возможно, открыт не тот блок.', 6)

    print(f'Встреча:  {title or "—"}')
    print(f'Дата:     {mdate.strftime("%Y-%m-%d") if mdate else "—"}  {mtime or ""}')
    print(f'Студентов: {len(students)}')
    if others:
        print('Без ISU (в файл не попадут): ' + ', '.join(p["name"] for p in others))
    print('По группам: ' + ', '.join(f'{g}: {n}' for g, n in sorted(Counter(p['group'] for p in students).items())))
    unchecked = [p for p in students if len(p['name'].split()) > 2 and p['isu'] not in overrides]
    if unchecked:
        print('\nИмена длиннее двух слов — проверьте порядок «Фамилия Имя».')
        print(f'Что не так — впишите в {os.path.basename(OVERRIDES)}, и это применится ко всем будущим выгрузкам:')
        for p in unchecked:
            print(f'  {p["isu"]}  {p["name"]}  →  {surname_first(p["name"])}')

    if args.only_print:
        for n, p in enumerate(students, 1):
            print(f'{n:3d}. {p["isu"]:<8} {p["group"]:<7} {swapped(p)}')
        return

    day = (mdate or date.today()).strftime('%Y.%m.%d')
    m = re.search(r'\bR\s*(\d+)\b', title or '')
    suffix = f' R{m.group(1)}' if m else ''
    path = os.path.join(args.outdir, f'{args.prefix} {day}{suffix}.csv')
    os.makedirs(args.outdir, exist_ok=True)
    if os.path.exists(path) and not args.force:
        die(f'файл уже существует:\n  {path}\nЗапустите с --force, чтобы перезаписать.', 7)

    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        # Первые два столбца — формат админки lab_grader («Баллы из файла»):
        # ФИО и значение (1 — присутствовал). Остальные lab_grader не читает.
        w.writerow(['Фамилия Имя', 'Присутствие', 'ISU', 'ФИО в Толке', 'Группа'])
        for p in sorted(students, key=lambda p: swapped(p).lower()):
            w.writerow([swapped(p), 1, p['isu'], p['name'], p['group']])
    print(f'\nСохранено: {path}')


if __name__ == '__main__':
    main()
