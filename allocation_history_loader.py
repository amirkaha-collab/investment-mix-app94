# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
import io
import logging
import re
from datetime import datetime
from typing import Optional

import numpy as np
import pandas as pd
import requests
import streamlit as st

logger = logging.getLogger(__name__)

_INVIS_RE = re.compile(
    r'[\u200b\u200c\u200d\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069\ufeff\u00a0\u00ad]'
)

_DATE_KEYWORDS = {
    'תאריך', 'חודש', 'חודשים', 'תקופה', 'חודש דיווח', 'תאריך דיווח',
    'month', 'months', 'date', 'period', 'report month', 'report date',
}
_TYPE_KEYWORDS = {'סוג', 'type', 'kind', 'סוג התאריך', 'period type'}
_MONTH_TYPE_VALUES = {'month', 'monthly', 'חודש', 'חודשי'}
_YEAR_TYPE_VALUES = {'year', 'yearly', 'שנה', 'שנתי'}

_HEB_MONTHS = {
    'ינואר': 1, 'פברואר': 2, 'מרץ': 3, 'מרס': 3, 'אפריל': 4, 'מאי': 5, 'יוני': 6,
    'יולי': 7, 'אוגוסט': 8, 'ספטמבר': 9, 'אוקטובר': 10, 'נובמבר': 11, 'דצמבר': 12,
}
_EN_MONTHS = {
    'jan': 1, 'january': 1, 'feb': 2, 'february': 2, 'mar': 3, 'march': 3,
    'apr': 4, 'april': 4, 'may': 5, 'jun': 6, 'june': 6, 'jul': 7, 'july': 7,
    'aug': 8, 'august': 8, 'sep': 9, 'sept': 9, 'september': 9, 'oct': 10,
    'october': 10, 'nov': 11, 'november': 11, 'dec': 12, 'december': 12,
}

_SHEET_META = {
    'הראל כללי': {'manager': 'הראל', 'track': 'כללי'},
    'הראל מנייתי': {'manager': 'הראל', 'track': 'מנייתי'},
}
_MANAGER_PATTERNS = ['הראל', 'מגדל', 'כלל', 'מנורה', 'הפניקס', 'אנליסט', 'מיטב', 'ילין', 'פסגות', 'אלטשולר']
_TRACK_PATTERNS = {'מנייתי': 'מנייתי', 'מניות': 'מנייתי', 'כללי': 'כללי', 'כלל': 'כללי'}


def _clean(v: object) -> str:
    return _INVIS_RE.sub('', str(v)).strip()


def _norm(v: object) -> str:
    return _clean(v).lower().replace('_', ' ').replace('-', ' ')


def _is_blank(v: object) -> bool:
    return _norm(v) in {'', 'nan', 'none', 'nat'}


def _extract_sheet_id(url: str) -> str:
    m = re.search(r'/spreadsheets/d/([a-zA-Z0-9_-]+)', url)
    if not m:
        raise ValueError(f'לא ניתן לחלץ Sheet ID מהכתובת: {url}')
    return m.group(1)


def _xlsx_export_url(sheet_id: str) -> str:
    return f'https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=xlsx'


def _csv_export_url(sheet_id: str, gid: int = 0) -> str:
    return f'https://docs.google.com/spreadsheets/d/{sheet_id}/export?format=csv&gid={gid}'


def _infer_meta(sheet_name: str) -> dict:
    s = _clean(sheet_name)
    for key, meta in _SHEET_META.items():
        if _clean(key) in s:
            return meta
    manager = next((m for m in _MANAGER_PATTERNS if m in s), s)
    track = 'כללי'
    for pat, val in _TRACK_PATTERNS.items():
        if pat in s:
            track = val
            break
    return {'manager': manager, 'track': track}


def _read_csv_rows(text: str) -> list[list[str]]:
    out = []
    reader = csv.reader(io.StringIO(text))
    for row in reader:
        cleaned = [_clean(c) for c in row]
        if any(not _is_blank(c) for c in cleaned):
            out.append(cleaned)
    return out


def _read_excel_rows(raw_df: pd.DataFrame) -> list[list[str]]:
    out = []
    for _, row in raw_df.iterrows():
        cleaned = [_clean(v) for v in row.tolist()]
        if any(not _is_blank(c) for c in cleaned):
            out.append(cleaned)
    return out


def _pad_rows(rows: list[list[str]]) -> list[list[str]]:
    max_cols = max((len(r) for r in rows), default=0)
    return [r + [''] * (max_cols - len(r)) for r in rows]


def _is_numeric_like(value: object) -> bool:
    s = _clean(value).replace('%', '').replace(',', '.').replace('−', '-').strip()
    return bool(s) and bool(re.fullmatch(r'-?\d+(?:\.\d+)?', s))


def _header_row_score(row: list[str]) -> int:
    norm_cells = [_norm(c) for c in row if not _is_blank(c)]
    if not norm_cells:
        return -999
    score = 0
    for cell in norm_cells:
        if any(k == cell or k in cell for k in _DATE_KEYWORDS):
            score += 5
        if any(k in cell for k in _TYPE_KEYWORDS):
            score += 2
        if not _is_numeric_like(cell):
            score += 1
    if sum(not _is_numeric_like(c) for c in norm_cells) >= 3:
        score += 2
    return score


def _find_header_row(rows: list[list[str]], max_scan: int = 15) -> int:
    best_idx, best_score = 0, -999
    for i, row in enumerate(rows[:max_scan]):
        score = _header_row_score(row)
        if score > best_score:
            best_idx, best_score = i, score
    return best_idx


def _segment_columns(rows: list[list[str]], header_idx: int) -> list[tuple[int, int]]:
    padded = _pad_rows(rows)
    max_cols = len(padded[0]) if padded else 0
    segments = []
    start = None
    end_scan_row = min(len(padded), header_idx + 8)
    for c in range(max_cols):
        active = any(not _is_blank(padded[r][c]) for r in range(header_idx, end_scan_row))
        if active and start is None:
            start = c
        elif not active and start is not None:
            if c - start >= 3:
                segments.append((start, c))
            start = None
    if start is not None and max_cols - start >= 3:
        segments.append((start, max_cols))
    return segments


def _slice_table_blocks(rows: list[list[str]]) -> list[pd.DataFrame]:
    if not rows:
        return []
    padded = _pad_rows(rows)
    header_idx = _find_header_row(padded)
    segments = _segment_columns(padded, header_idx)
    dfs = []
    if not segments:
        segments = [(0, len(padded[0]))]
    for start, end in segments:
        block_rows = []
        for row in padded[header_idx:]:
            sliced = row[start:end]
            if any(not _is_blank(c) for c in sliced):
                block_rows.append(sliced)
        if len(block_rows) < 2:
            continue
        headers = [(_clean(h) or f'Unnamed_{i}') for i, h in enumerate(block_rows[0])]
        # de-dupe
        seen, dedup = {}, []
        for i, h in enumerate(headers):
            n = seen.get(h, 0)
            seen[h] = n + 1
            dedup.append(h if n == 0 else f'{h}__{n+1}')
        df = pd.DataFrame(block_rows[1:], columns=dedup)
        df = df.dropna(how='all').reset_index(drop=True)
        df.attrs['header_row_index'] = header_idx
        df.attrs['col_segment'] = (start, end)
        dfs.append(df)
    return dfs


def _coerce_year(y: object) -> Optional[int]:
    s = _clean(y)
    m = re.search(r'(19\d{2}|20\d{2})', s)
    if m:
        return int(m.group(1))
    if re.fullmatch(r'\d{2}', s):
        yy = int(s)
        return 2000 + yy if yy <= 50 else 1900 + yy
    return None


def _coerce_month(mv: object) -> Optional[int]:
    s = _norm(mv)
    if not s:
        return None
    if s.isdigit() and 1 <= int(s) <= 12:
        return int(s)
    for name, month in _HEB_MONTHS.items():
        if name in s:
            return month
    for name, month in _EN_MONTHS.items():
        if re.search(rf'\b{name}\b', s):
            return month
    return None


def _parse_excel_serial(value: object) -> Optional[datetime]:
    try:
        f = float(str(value).strip())
    except Exception:
        return None
    if f < 20000 or f > 80000:
        return None
    ts = pd.to_datetime('1899-12-30') + pd.to_timedelta(f, unit='D')
    return ts.replace(day=1).to_pydatetime()


def _parse_date_value(val: object) -> Optional[datetime]:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    if isinstance(val, (datetime, pd.Timestamp)):
        return pd.Timestamp(val).replace(day=1).to_pydatetime()
    serial = _parse_excel_serial(val)
    if serial is not None:
        return serial
    s = _clean(val)
    if not s:
        return None
    # yyyy-mm / yyyy-mm-dd / mm.yyyy / yyyymm
    for pat, mode in [
        (r'^(\d{4})-(\d{1,2})(?:-\d{1,2})?$', 'ym'),
        (r'^(\d{1,2})[./-](\d{4})$', 'my'),
        (r'^(\d{4})(\d{2})$', 'ym'),
    ]:
        m = re.match(pat, s)
        if m:
            a, b = int(m.group(1)), int(m.group(2))
            if mode == 'ym' and 1 <= b <= 12:
                return datetime(a, b, 1)
            if mode == 'my' and 1 <= a <= 12:
                return datetime(b, a, 1)
    for fmt in ('%Y-%m-%d', '%Y-%m', '%d/%m/%Y', '%m/%Y', '%d-%m-%Y', '%d.%m.%Y'):
        try:
            return datetime.strptime(s, fmt).replace(day=1)
        except ValueError:
            pass
    s_norm = _norm(s)
    for name, month in {**_EN_MONTHS, **_HEB_MONTHS}.items():
        if name in s_norm:
            y = _coerce_year(s_norm)
            if y:
                return datetime(y, month, 1)
    try:
        ts = pd.to_datetime(s, dayfirst=True, errors='coerce')
        if pd.notna(ts):
            return ts.replace(day=1).to_pydatetime()
    except Exception:
        pass
    return None


def _parse_percent(val: object) -> Optional[float]:
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return None
    raw = _clean(val)
    if not raw:
        return None
    s = raw.replace('%', '').replace(',', '.').replace('−', '-').strip()
    if not re.fullmatch(r'-?\d+(?:\.\d+)?', s):
        return None
    f = float(s)
    if '%' in raw:
        return round(f, 4)
    if -1 <= f <= 1 and (raw.startswith('0.') or raw.startswith('-0.') or raw in {'0', '1'}):
        return round(f * 100, 4)
    return round(f, 4)


def _find_date_col(columns: list[str]) -> Optional[str]:
    for c in columns:
        txt = _norm(c)
        if any(k == txt or k in txt for k in _DATE_KEYWORDS) and not any(t in txt for t in _TYPE_KEYWORDS):
            return c
    return None


def _find_type_col(columns: list[str]) -> Optional[str]:
    for c in columns:
        txt = _norm(c)
        if any(k in txt for k in _TYPE_KEYWORDS):
            return c
    return None


def _looks_like_allocation_col(c: str) -> bool:
    txt = _norm(c)
    if not txt or txt.startswith('unnamed'):
        return False
    if any(k in txt for k in _DATE_KEYWORDS) or any(k in txt for k in _TYPE_KEYWORDS):
        return False
    return True


def _normalise_long_df(df: pd.DataFrame, sheet_name: str) -> pd.DataFrame:
    if df.empty:
        return pd.DataFrame()
    meta = _infer_meta(sheet_name)
    cols = list(df.columns)
    date_col = _find_date_col(cols)
    type_col = _find_type_col(cols)
    if not date_col:
        return pd.DataFrame()

    work = df.copy()
    if type_col:
        vals = work[type_col].astype(str).map(_norm)
        if vals.isin(_MONTH_TYPE_VALUES).any():
            work = work[vals.isin(_MONTH_TYPE_VALUES)].copy()
            freq = 'Month'
        elif vals.isin(_YEAR_TYPE_VALUES).any():
            work = work[vals.isin(_YEAR_TYPE_VALUES)].copy()
            freq = 'Year'
        else:
            freq = 'Unknown'
    else:
        freq = 'Unknown'

    alloc_cols = [c for c in cols if c not in {date_col, type_col} and _looks_like_allocation_col(c)]
    rows = []
    for _, row in work.iterrows():
        dt = _parse_date_value(row.get(date_col))
        if dt is None:
            continue
        for col in alloc_cols:
            val = _parse_percent(row.get(col))
            if val is None:
                continue
            rows.append({
                'manager': meta['manager'], 'track': meta['track'], 'date': pd.Timestamp(dt),
                'year': dt.year, 'month': dt.month, 'allocation_name': _clean(col),
                'allocation_value': val, 'source_sheet': sheet_name, 'frequency': freq,
            })
    return pd.DataFrame(rows)


def _collapse_monthly_duplicates(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty:
        return df
    out = df.copy()
    out['date'] = pd.to_datetime(out['date'], errors='coerce').dt.to_period('M').dt.to_timestamp()
    out = out.dropna(subset=['date'])
    keep_cols = ['manager', 'track', 'date', 'allocation_name', 'source_sheet']
    if 'frequency' in out.columns:
        keep_cols.append('frequency')
    out = out.groupby(keep_cols, as_index=False)['allocation_value'].mean()
    out['year'] = out['date'].dt.year
    out['month'] = out['date'].dt.month
    return out.sort_values(['manager', 'track', 'allocation_name', 'date']).reset_index(drop=True)


def _prefer_monthly(df: pd.DataFrame) -> pd.DataFrame:
    if df.empty or 'frequency' not in df.columns:
        return df
    rows = []
    for (manager, track), g in df.groupby(['manager', 'track'], sort=False):
        if (g['frequency'] == 'Month').any():
            rows.append(g[g['frequency'] == 'Month'])
        else:
            rows.append(g)
    return pd.concat(rows, ignore_index=True) if rows else df


def _normalise_blocks(blocks: list[pd.DataFrame], sheet_name: str, debug: list[str]) -> pd.DataFrame:
    frames = []
    for idx, block in enumerate(blocks, start=1):
        try:
            norm = _normalise_long_df(block, sheet_name)
            if not norm.empty:
                frames.append(norm)
                dates = norm['date'].sort_values().unique()
                debug.append(
                    f"ℹ️ {sheet_name} | בלוק {idx}: {len(norm)} שורות | {len(dates)} חודשים | "
                    f"{pd.Timestamp(dates[0]).date()} → {pd.Timestamp(dates[-1]).date()}"
                )
        except Exception as e:
            debug.append(f'⚠️ {sheet_name} | בלוק {idx}: {e}')
    if not frames:
        debug.append(f'⚠️ {sheet_name}: לא זוהה בלוק נתונים תקין')
        return pd.DataFrame()
    df = pd.concat(frames, ignore_index=True)
    df = _collapse_monthly_duplicates(df)
    df = _prefer_monthly(df)
    return df


def _load_via_public_xlsx(sheet_id: str, debug: list[str]) -> pd.DataFrame:
    try:
        r = requests.get(_xlsx_export_url(sheet_id), timeout=30, allow_redirects=True)
        if r.status_code != 200:
            debug.append(f'⚠️ הורדת XLSX נכשלה (HTTP {r.status_code})')
            return pd.DataFrame()
        excel = pd.ExcelFile(io.BytesIO(r.content), engine='openpyxl')
        frames = []
        for sheet_name in excel.sheet_names:
            raw = pd.read_excel(excel, sheet_name=sheet_name, header=None, dtype=str)
            rows = _read_excel_rows(raw)
            blocks = _slice_table_blocks(rows)
            norm = _normalise_blocks(blocks, sheet_name, debug)
            if not norm.empty:
                frames.append(norm)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    except Exception as e:
        debug.append(f'⚠️ טעינת XLSX ציבורי נכשלה: {e}')
        return pd.DataFrame()


def _discover_sheet_gids(sheet_id: str, max_probe: int = 20) -> list[tuple[str, int]]:
    found: list[tuple[str, int]] = []
    try:
        r = requests.get(f'https://docs.google.com/spreadsheets/d/{sheet_id}/edit', timeout=20)
        html = r.text
        for a, b in re.findall(r'"sheetId":(\d+).*?"title":"([^"]+)"', html, flags=re.S):
            pair = (_clean(b), int(a))
            if pair not in found:
                found.append(pair)
    except Exception:
        pass
    if found:
        return found
    for gid in range(max_probe):
        try:
            rr = requests.get(_csv_export_url(sheet_id, gid), timeout=10)
            if rr.status_code == 200 and 'html' not in rr.headers.get('Content-Type', '').lower() and len(rr.text.strip()) > 20:
                found.append((f'גליון_{gid}', gid))
        except Exception:
            pass
    return found or [('גליון_0', 0)]


def _load_sheet_via_csv(sheet_id: str, gid: int, sheet_name: str, debug: list[str]) -> pd.DataFrame:
    try:
        r = requests.get(_csv_export_url(sheet_id, gid), timeout=20, allow_redirects=True)
        if r.status_code != 200 or 'html' in r.headers.get('Content-Type', '').lower():
            return pd.DataFrame()
        rows = _read_csv_rows(r.text)
        blocks = _slice_table_blocks(rows)
        return _normalise_blocks(blocks, sheet_name, debug)
    except Exception as e:
        debug.append(f'⚠️ גליון {sheet_name} (gid={gid}): {e}')
        return pd.DataFrame()


def _load_via_gspread(sheet_url: str, debug: list[str]) -> pd.DataFrame:
    try:
        import gspread
        from google.oauth2.service_account import Credentials
        creds_dict = dict(st.secrets['gcp_service_account'])
        scopes = ['https://www.googleapis.com/auth/spreadsheets.readonly', 'https://www.googleapis.com/auth/drive.readonly']
        creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
        gc = gspread.authorize(creds)
        sh = gc.open_by_url(sheet_url)
        frames = []
        for ws in sh.worksheets():
            data = ws.get_all_values()
            rows = [[_clean(c) for c in row] for row in data if any(not _is_blank(c) for c in row)]
            blocks = _slice_table_blocks(rows)
            norm = _normalise_blocks(blocks, ws.title, debug)
            if not norm.empty:
                frames.append(norm)
        return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()
    except Exception as e:
        debug.append(f'gspread נכשל: {e}')
        return pd.DataFrame()


@st.cache_data(ttl=3600, show_spinner=False)
def load_allocation_history(sheet_url: str) -> tuple[pd.DataFrame, list[str]]:
    debug: list[str] = []
    if not sheet_url or not sheet_url.strip():
        return pd.DataFrame(), ['לא הוגדר קישור ל-Google Sheets']

    if hasattr(st, 'secrets') and 'gcp_service_account' in st.secrets:
        df = _load_via_gspread(sheet_url, debug)
        if not df.empty:
            df = _collapse_monthly_duplicates(_prefer_monthly(df))
            return df, debug

    try:
        sheet_id = _extract_sheet_id(sheet_url)
    except ValueError as e:
        return pd.DataFrame(), [str(e)]

    df = _load_via_public_xlsx(sheet_id, debug)
    if df.empty:
        frames = []
        for sheet_name, gid in _discover_sheet_gids(sheet_id):
            part = _load_sheet_via_csv(sheet_id, gid, sheet_name, debug)
            if not part.empty:
                frames.append(part)
        df = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()

    if df.empty:
        return pd.DataFrame(), debug + ['לא נטענו נתונים מאף גליון']

    df = _collapse_monthly_duplicates(_prefer_monthly(df))
    if not df.empty:
        dates = sorted(pd.to_datetime(df['date']).dropna().unique())
        debug.append(
            f"✅ נטענו {len(df):,} שורות | {len(dates)} חודשי תצפית | "
            f"{pd.Timestamp(dates[0]).date()} → {pd.Timestamp(dates[-1]).date()}"
        )
    return df, debug
