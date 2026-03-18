# -*- coding: utf-8 -*-
from __future__ import annotations

from datetime import date, timedelta
import pandas as pd
import streamlit as st

from allocation_history_loader import load_allocation_history
from allocation_history_charts import (
    build_timeseries_chart,
    build_snapshot_chart,
    build_delta_chart,
    build_heatmap,
    build_summary_stats,
    build_ranking_chart,
    build_track_gap_chart,
    build_vs_benchmark_chart,
)

ALLOCATION_SHEET_URL: str = (
    'https://docs.google.com/spreadsheets/d/1XuUz5--HhUmcG1YTgktkmmTypicFIaND2dltR-dA0FE/edit?gid=0#gid=0'
)


def _safe_plotly(fig, key=None):
    try:
        st.plotly_chart(fig, use_container_width=True, key=key)
    except TypeError:
        st.plotly_chart(fig, key=key)


def _to_csv_bytes(df: pd.DataFrame) -> bytes:
    return df.to_csv(index=False, encoding='utf-8-sig').encode('utf-8-sig')


def _filter_by_range(df: pd.DataFrame, range_label: str, custom_start: date | None) -> pd.DataFrame:
    if df.empty:
        return df
    work = df.copy()
    work['date'] = pd.to_datetime(work['date'], errors='coerce')
    work = work.dropna(subset=['date'])
    if work.empty:
        return work
    max_date = work['date'].max().normalize()
    if range_label == 'הכל':
        return work
    if range_label == 'YTD':
        start = pd.Timestamp(max_date.year, 1, 1)
    elif range_label == '1Y':
        start = (max_date - pd.DateOffset(years=1)).normalize()
    elif range_label == '3Y':
        start = (max_date - pd.DateOffset(years=3)).normalize()
    elif range_label == '5Y':
        start = (max_date - pd.DateOffset(years=5)).normalize()
    elif range_label == 'מותאם אישית' and custom_start:
        start = pd.Timestamp(custom_start)
    else:
        return work
    return work[work['date'] >= start].copy()


def render_allocation_history():
    with st.expander('📊 היסטוריית אלוקציה', expanded=False):
        if not ALLOCATION_SHEET_URL.strip():
            st.info('יש להגדיר קישור ל-Google Sheets במשתנה ALLOCATION_SHEET_URL.')
            return

        with st.spinner('טוען נתוני אלוקציה...'):
            df_all, load_errors = load_allocation_history(ALLOCATION_SHEET_URL)

        if load_errors:
            with st.expander('🛠️ בדיקות טעינה וסינון', expanded=False):
                for msg in load_errors:
                    st.caption(msg)

        if df_all.empty:
            st.error('לא נטענו נתונים מהגיליון.')
            return

        # Use monthly data for charts when available.
        if 'frequency' in df_all.columns and (df_all['frequency'] == 'Month').any():
            df_all = df_all[df_all['frequency'] == 'Month'].copy()

        st.markdown('#### 🎛️ סינון נתונים')
        c1, c2, c3 = st.columns(3)
        with c1:
            managers = sorted(df_all['manager'].dropna().unique().tolist())
            sel_managers = st.multiselect('מנהל השקעות', managers, default=managers, key='ah_managers', help='בחירת גוף מוסדי אחד או יותר.')
        with c2:
            tracks = sorted(df_all[df_all['manager'].isin(sel_managers)]['track'].dropna().unique().tolist()) if sel_managers else []
            sel_tracks = st.multiselect('מסלול', tracks, default=tracks, key='ah_tracks', help='לרוב כללי או מנייתי.')
        with c3:
            allocs = sorted(df_all[df_all['manager'].isin(sel_managers) & df_all['track'].isin(sel_tracks)]['allocation_name'].dropna().unique().tolist()) if sel_managers and sel_tracks else []
            default_allocs = allocs[:4] if len(allocs) > 4 else allocs
            sel_allocs = st.multiselect('רכיב אלוקציה', allocs, default=default_allocs, key='ah_allocs', help='לדוגמה מניות, חו"ל, מט"ח, לא סחיר.')

        t1, t2 = st.columns([2, 2])
        with t1:
            range_label = st.radio(
                'טווח זמן',
                ['הכל', 'YTD', '1Y', '3Y', '5Y', 'מותאם אישית'],
                index=0,
                horizontal=True,
                key='ah_range',
                label_visibility='collapsed',
                help='טווח הזמן משפיע על כל הגרפים והטבלאות בפיצ׳ר זה.'
            )
            st.caption('⏱️ בחירת טווח זמן')
        with t2:
            custom_start = None
            if range_label == 'מותאם אישית':
                min_d = pd.to_datetime(df_all['date']).min().date()
                max_d = pd.to_datetime(df_all['date']).max().date()
                custom_start = st.date_input('מתאריך', value=min_d, min_value=min_d, max_value=max_d, key='ah_custom_start', help='בחר תאריך פתיחה לטווח מותאם אישית.')

        if not sel_managers or not sel_tracks or not sel_allocs:
            st.info('יש לבחור לפחות מנהל, מסלול ורכיב אחד.')
            return

        df = df_all[
            df_all['manager'].isin(sel_managers) &
            df_all['track'].isin(sel_tracks) &
            df_all['allocation_name'].isin(sel_allocs)
        ].copy()
        df = _filter_by_range(df, range_label, custom_start)
        if df.empty:
            st.warning('אין נתונים לסינון הנוכחי.')
            return

        # Diagnostics
        months = sorted(df['date'].dt.to_period('M').astype(str).unique().tolist())
        with st.expander('🧪 פרטי סינון', expanded=False):
            st.write({'חודשי תצפית': len(months), 'מתאריך': str(df['date'].min().date()), 'עד תאריך': str(df['date'].max().date()), 'שורות לאחר סינון': int(len(df))})
            st.dataframe(df[['manager', 'track', 'allocation_name', 'date', 'allocation_value']].sort_values('date').head(20), use_container_width=True, hide_index=True)

        tab_ts, tab_snap, tab_delta, tab_heat, tab_stats, tab_rank, tab_adv = st.tabs([
            '📈 סדרת זמן', '📍 Snapshot', '🔄 שינוי / Delta', '🌡️ Heatmap', '📊 סטטיסטיקות', '🏆 דירוג', '🔬 ניתוח מתקדם'
        ])

        with tab_ts:
            fig = build_timeseries_chart(df, title='חשיפה לאורך זמן')
            _safe_plotly(fig, key='ah_ts')
            st.download_button('⬇️ ייצוא CSV', data=_to_csv_bytes(df), file_name='allocation_history_filtered.csv', mime='text/csv', key='ah_dl_ts', help='הורדת הנתונים המסוננים כפי שהם מוצגים כעת.')

        with tab_snap:
            min_d = df['date'].min().date()
            max_d = df['date'].max().date()
            snap_date = st.date_input('בחר תאריך Snapshot', value=max_d, min_value=min_d, max_value=max_d, key='ah_snap_date', help='מציג את הערך האחרון הידוע עד התאריך שנבחר.')
            fig_snap = build_snapshot_chart(df, pd.Timestamp(snap_date))
            _safe_plotly(fig_snap, key='ah_snap')
            snap_df = df[df['date'] <= pd.Timestamp(snap_date)]
            if not snap_df.empty:
                idx = snap_df.groupby(['manager', 'track', 'allocation_name'])['date'].idxmax()
                table = snap_df.loc[idx][['manager', 'track', 'allocation_name', 'allocation_value', 'date']].sort_values('allocation_value', ascending=False)
                table.columns = ['מנהל', 'מסלול', 'רכיב', 'ערך (%)', 'תאריך']
                st.dataframe(table.reset_index(drop=True), use_container_width=True, hide_index=True)

        with tab_delta:
            min_d = df['date'].min().date()
            max_d = df['date'].max().date()
            default_a = max(min_d, max_d - timedelta(days=365))
            dc1, dc2 = st.columns(2)
            with dc1:
                date_a = st.date_input('תאריך A (מוצא)', value=default_a, min_value=min_d, max_value=max_d, key='ah_date_a', help='נקודת ההשוואה הראשונה.')
            with dc2:
                date_b = st.date_input('תאריך B (יעד)', value=max_d, min_value=min_d, max_value=max_d, key='ah_date_b', help='נקודת ההשוואה השנייה.')
            if date_a >= date_b:
                st.warning('תאריך A חייב להיות לפני תאריך B.')
            else:
                fig_delta, delta_df = build_delta_chart(df, pd.Timestamp(date_a), pd.Timestamp(date_b))
                _safe_plotly(fig_delta, key='ah_delta')
                if not delta_df.empty:
                    st.dataframe(delta_df.reset_index(drop=True), use_container_width=True, hide_index=True)
                    st.download_button('⬇️ ייצוא Delta CSV', data=_to_csv_bytes(delta_df), file_name='allocation_delta.csv', mime='text/csv', key='ah_dl_delta')

        with tab_heat:
            heat_df = df.copy()
            if len(heat_df['date'].dt.to_period('M').unique()) > 36:
                cutoff = heat_df['date'].max() - pd.DateOffset(months=36)
                heat_df = heat_df[heat_df['date'] >= cutoff]
            _safe_plotly(build_heatmap(heat_df, title='Heatmap — חשיפה חודשית'), key='ah_heat')

        with tab_stats:
            stats_df = build_summary_stats(df)
            if stats_df.empty:
                st.info('אין נתוני סטטיסטיקה.')
            else:
                st.dataframe(stats_df.reset_index(drop=True), use_container_width=True, hide_index=True)
                st.download_button('⬇️ ייצוא סטטיסטיקות', data=_to_csv_bytes(stats_df), file_name='allocation_stats.csv', mime='text/csv', key='ah_dl_stats')

        with tab_rank:
            rank_alloc = st.selectbox('רכיב לדירוג', options=sorted(df['allocation_name'].unique()), key='ah_rank_alloc', help='הדירוג יוצג לפי רכיב אחד בכל פעם.')
            rank_df = df[df['allocation_name'] == rank_alloc].copy()
            if rank_df.empty:
                st.info('אין נתונים לדירוג.')
            else:
                _safe_plotly(build_ranking_chart(rank_df, title=f'דירוג מנהלים לאורך זמן — {rank_alloc}'), key='ah_rank')

        with tab_adv:
            adv1, adv2 = st.tabs(['📐 פער בין מסלולים', '📏 פער מול ממוצע קבוצה'])
            with adv1:
                managers_with_multi = [m for m in sel_managers if df[df['manager'] == m]['track'].nunique() >= 2]
                if not managers_with_multi:
                    st.info('אין גוף עם יותר ממסלול אחד בסינון הנוכחי.')
                else:
                    adv_mgr = st.selectbox('מנהל', options=managers_with_multi, key='ah_adv_mgr')
                    mgr_tracks = sorted(df[df['manager'] == adv_mgr]['track'].unique())
                    alloc_options = sorted(df[df['manager'] == adv_mgr]['allocation_name'].unique())
                    ac1, ac2, ac3 = st.columns(3)
                    with ac1:
                        t_a = st.selectbox('מסלול A', mgr_tracks, key='ah_ta')
                    with ac2:
                        t_b = st.selectbox('מסלול B', mgr_tracks, index=min(1, len(mgr_tracks)-1), key='ah_tb')
                    with ac3:
                        gap_alloc = st.selectbox('רכיב', alloc_options, key='ah_gap_alloc')
                    if t_a != t_b:
                        _safe_plotly(build_track_gap_chart(df, adv_mgr, t_a, t_b, gap_alloc), key='ah_track_gap')
                    else:
                        st.info('יש לבחור שני מסלולים שונים.')
            with adv2:
                bench_mgr = st.selectbox('מנהל להשוואה', options=sel_managers, key='ah_bench_mgr')
                bench_track = st.selectbox('מסלול', options=sorted(df[df['manager'] == bench_mgr]['track'].unique()), key='ah_bench_track')
                bench_alloc = st.selectbox('רכיב', options=sorted(df[df['manager'] == bench_mgr]['allocation_name'].unique()), key='ah_bench_alloc')
                bench_mode = st.radio('Benchmark', ['average', 'median'], horizontal=True, key='ah_bench_mode')
                _safe_plotly(build_vs_benchmark_chart(df, bench_mgr, bench_track, bench_alloc, bench_mode), key='ah_vs_benchmark')
