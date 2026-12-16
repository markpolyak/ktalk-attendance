#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Строит name_overrides.csv из выгрузок списков потока ИТМО (potok_list_excel*.xls).

Выгрузки — это HTML-таблицы с колонками «Таб. номер» (он же ISU) и «Ф.И.О.»
в порядке «Фамилия Имя Отчество». «Толк» отдаёт имена в обратном порядке и без
отчеств, поэтому официальные списки — источник правды для колонки «Фамилия Имя».

Использование:
    python3 build_name_overrides.py                     # все ~/Downloads/potok_list_excel*.xls
    python3 build_name_overrides.py файл1.xls ...   # конкретные файлы
"""

import csv
import glob
import os
import re
import sys

import pandas as pd

TOOLS = os.path.dirname(os.path.abspath(__file__))
OVERRIDES = os.path.join(TOOLS, 'name_overrides.csv')
DEFAULT_GLOB = os.path.expanduser('~/Downloads/potok_list_excel*.xls')

# Отчества: Николаевна, Сергеевич, Ильич, Кузьминична.
PATRONYMIC = re.compile(r'(ич|вна|чна|шна)$', re.I)
# Тюркские отчества идут двумя словами: «Рашад Эльдар Оглы».
OGLY = {'оглы', 'кызы', 'угли', 'уулу'}


def surname_name(fio):
    """«Фамилия Имя Отчество» → «Фамилия Имя».

    Отчество отбрасываем только когда узнаём его по окончанию. Иностранные имена
    («Нгуен Ван Ань», «Гарсиа Лопес Хуан Карлос») остаются целиком: где там имя,
    а где фамилия, по написанию не определить, а порядок в выгрузке уже верный.
    """
    w = fio.split()
    if len(w) >= 3 and w[-1].lower() in OGLY:
        return ' '.join(w[:-2])
    if len(w) >= 3 and PATRONYMIC.search(w[-1]):
        return ' '.join(w[:-1])
    return fio


def read_files(paths):
    people = {}
    for path in paths:
        tables = pd.read_html(path)
        if not tables:
            print(f'{os.path.basename(path)}: таблиц не найдено, пропускаю')
            continue
        d = tables[0]
        d.columns = d.iloc[0]
        d = d.iloc[1:]
        if 'Таб. номер' not in d.columns or 'Ф.И.О.' not in d.columns:
            print(f'{os.path.basename(path)}: нет колонок «Таб. номер» / «Ф.И.О.», пропускаю')
            continue
        n = 0
        for _, r in d.iterrows():
            isu = str(r['Таб. номер']).strip()
            fio = ' '.join(str(r['Ф.И.О.']).split())
            if isu.isdigit() and fio:
                people[isu] = fio
                n += 1
        print(f'{os.path.basename(path)}: {n} студентов')
    return people


def main():
    paths = sys.argv[1:] or sorted(glob.glob(DEFAULT_GLOB))
    if not paths:
        print(f'Не найдено ни одного файла по маске {DEFAULT_GLOB}', file=sys.stderr)
        sys.exit(1)

    people = read_files(paths)
    if not people:
        print('Ни одной записи не прочитано.', file=sys.stderr)
        sys.exit(2)

    old = {}
    if os.path.exists(OVERRIDES):
        with open(OVERRIDES, encoding='utf-8-sig', newline='') as f:
            for row in csv.reader(f):
                if len(row) >= 2 and row[0].strip().isdigit():
                    old[row[0].strip()] = row[1].strip()

    new = {isu: surname_name(fio) for isu, fio in people.items()}
    # Записи, которых нет в свежих выгрузках, сохраняем: это могут быть ручные правки.
    merged = dict(old)
    merged.update(new)

    changed = [(i, old[i], new[i]) for i in new if i in old and old[i] != new[i]]
    added = [i for i in new if i not in old]
    kept = [i for i in old if i not in new]

    with open(OVERRIDES, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.writer(f)
        w.writerow(['ISU', 'Фамилия Имя'])
        for isu, sn in sorted(merged.items(), key=lambda kv: kv[1]):
            w.writerow([isu, sn])

    print(f'\nЗаписано {len(merged)} строк в {os.path.basename(OVERRIDES)}')
    print(f'  добавлено: {len(added)}, изменено: {len(changed)}, сохранено вне выгрузок: {len(kept)}')
    for isu, was, now in changed:
        print(f'  {isu}: «{was}» → «{now}»')


if __name__ == '__main__':
    main()
