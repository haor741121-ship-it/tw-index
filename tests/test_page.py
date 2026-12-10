"""台股指數 網頁：自動化功能測試（按鈕、下載、複製、導覽、即時／快照兩種情境）

用法：python3 test_page.py index.html [輸出資料夾]
需要：Python Playwright；Chrome 位於 /usr/bin/google-chrome（或設定 CHROME 環境變數）
做法：用 page.route 攔截鉅亨網與 FinMind 的請求，回傳和真實 API 同格式的模擬資料，
      所以不需要網路也能完整測試。結束時印出每一項 PASS/FAIL，任何 FAIL 會以 exit code 1 結束。
"""
import asyncio, json, math, os, re, sys, datetime
from playwright.async_api import async_playwright

HTML = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else 'index.html')
OUT = os.path.abspath(sys.argv[2] if len(sys.argv) > 2 else os.path.dirname(HTML)); os.makedirs(OUT, exist_ok=True)
CHROME = os.environ.get('CHROME', '/usr/bin/google-chrome')

src = open(HTML, encoding='utf-8').read()
SNAP = json.loads(re.search(r'<script id="snapshot"[^>]*>(.*?)</script>', src, re.S).group(1))
LOG = json.loads(re.search(r'<script id="iterlog"[^>]*>(.*?)</script>', src, re.S).group(1))


def ts(d):
    return int(datetime.datetime.fromisoformat(d + 'T00:00:00+08:00').timestamp())


recent = SNAP['recent']
last = recent[-1]
QUOTE = {"statusCode": 200, "data": [
    {"0": "TWS:TSE01:INDEX", "6": SNAP['taiex']['close'], "21": SNAP['taiex']['prev'], "19": SNAP['taiex'].get('open'),
     "12": SNAP['taiex'].get('high'), "13": SNAP['taiex'].get('low'), "200007": ts(last['d']) + 13 * 3600 + 33 * 60},
    {"0": "TWS:OTC01:INDEX", "6": SNAP['otc']['close'], "21": SNAP['otc']['prev'], "200007": ts(last['d']) + 13 * 3600 + 33 * 60}]}
start = ts(last['d']) + 9 * 3600
MIN = {"data": {"t": [start + 60 * i for i in range(271)][::-1],
                "c": [round(SNAP['taiex']['prev'] - 1500 * i / 270 + 100 * math.sin(i / 9), 2) for i in range(271)][::-1]}}
DAY = {"data": {"t": [ts(r['d']) for r in recent][::-1], "c": [r['c'] for r in recent][::-1]}}
FX = {"data": {"t": [ts(r['d']) for r in recent if r.get('fx')][::-1], "c": [r['fx'] for r in recent if r.get('fx')][::-1]}}
ch = SNAP.get('chips', {})
inst_rows = []
for r in ch.get('inst', []):
    for name, v in (("Foreign_Investor", r['f']), ("Investment_Trust", r['t']), ("Dealer_self", r['p']), ("total", r['s'])):
        inst_rows.append({"date": r['d'], "name": name, "buy": max(v, 0) * 1e8, "sell": max(-v, 0) * 1e8})
margin_rows = []
for r in ch.get('margin', []):
    margin_rows.append({"date": r['d'], "name": "MarginPurchaseMoney", "TodayBalance": r['m'] * 1e8})
    margin_rows.append({"date": r['d'], "name": "ShortSale", "TodayBalance": r['s']})
fut_rows = [{"date": r['d'], "institutional_investors": "外資", "long_open_interest_balance_volume": 10000,
             "short_open_interest_balance_volume": 10000 - r['n']} for r in ch.get('fut', [])]
price_rows = [{"date": r['d'], "close": r['c'], "open": r['c'], "max": r['c'], "min": r['c']} for r in recent[-5:]]

results = []


def check(name, ok, detail=''):
    results.append((name, bool(ok), detail))


async def scenario(p, mode):
    b = await p.chromium.launch(executable_path=CHROME)
    ctx = await b.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=2, accept_downloads=True)
    await ctx.grant_permissions(['clipboard-read', 'clipboard-write'])
    pg = await ctx.new_page()
    errs, calls = [], {'n': 0}

    async def h(route):
        u = route.request.url
        calls['n'] += 1
        if mode in ('fail', 'csp'):
            return await route.abort()
        body = None
        if 'quote/quotes' in u: body = QUOTE
        elif 'resolution=1' in u: body = MIN
        elif 'FX:USDTWD' in u: body = FX
        elif 'resolution=D' in u: body = DAY
        elif 'TaiwanStockTotalInstitutionalInvestors' in u: body = {"data": inst_rows}
        elif 'TaiwanStockTotalMarginPurchaseShortSale' in u: body = {"data": margin_rows}
        elif 'TaiwanFuturesInstitutionalInvestors' in u: body = {"data": fut_rows}
        elif 'TaiwanStockPrice' in u: body = {"data": price_rows}
        if body is None:
            return await route.abort()
        await route.fulfill(status=200, content_type='application/json',
                            headers={'access-control-allow-origin': '*'}, body=json.dumps(body))

    await ctx.route('https://**/*', h)
    pg.on('pageerror', lambda e: errs.append(str(e)))
    target = HTML
    if mode == 'csp':
        # 模擬 Claude App／預覽：用 CSP 禁止所有對外連線
        target = os.path.join(OUT, '_csp_test.html')
        open(target, 'w', encoding='utf-8').write(src.replace('<head>', '<head><meta http-equiv="Content-Security-Policy" content="connect-src \'none\'">', 1))
    await pg.goto('file://' + target)
    await pg.wait_for_timeout(1500)
    tag = f'[{mode}] '

    check(tag + '標題為「台股指數」', await pg.title() == '台股指數' and await pg.inner_text('h1') == '台股指數', await pg.title())
    price = await pg.inner_text('#price')
    check(tag + '指數數字有顯示', re.search(r'\d', price), price)
    pill = await pg.inner_text('#modePill')
    check(tag + '模式標籤正確', (pill == '快照') if mode != 'live' else (pill != '快照' and pill != '載入中'), pill)
    check(tag + '近一個月走勢圖有顯示', not await pg.eval_on_selector('#dailyWrap', 'e=>e.hidden'))
    paths = await pg.eval_on_selector_all('#daily svg path', 'es=>es.length')
    check(tag + '走勢圖有加權與匯率兩條線', paths >= 2, f'{paths} 條')
    fxl = await pg.inner_text('#fxLag') if not await pg.eval_on_selector('#fxLag', 'e=>e.hidden') else ''
    lfx = [r for r in recent if r.get('fx') is not None]
    if recent[-1].get('fx') is None and lfx:
        check(tag + '最新一天匯率缺值時有標示', '匯率尚未取得' in fxl and recent[-1]['d'][5:].replace('-', '/') in fxl and lfx[-1]['d'][5:].replace('-', '/') in fxl, fxl or '（無標示）')
    else:
        check(tag + '匯率齊全時不顯示缺值標示', fxl == '', fxl or '（無）')
    if mode == 'live':
        check(tag + '盤中走勢有顯示', not await pg.eval_on_selector('#intraWrap', 'e=>e.hidden'))
        it = await pg.inner_text('#intraTitle')
        md_ = last['d'][5:].replace('-', '/')
        today_ = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8))).strftime('%Y-%m-%d')
        check(tag + '盤中走勢標題標示日期（非今日時註明）', md_ in it and (('非今日' in it) if last['d'] != today_ else ('非今日' not in it)), it)
    for tid, label in (('instTbl', '三大法人'), ('marginTbl', '融資融券'), ('futTbl', '期貨淨口數')):
        n = await pg.eval_on_selector_all(f'#{tid} tr', 'es=>es.length')
        check(tag + f'{label}表格有資料', n >= 4, f'{n} 列')
    cm = await pg.inner_text('#chipsMode')
    check(tag + '籌碼資料來源標示', ('即時' in cm) if mode == 'live' else ('快照' in cm), cm)
    lag = (await pg.inner_text('#marginLag')).strip() if await pg.is_visible('#marginLag') else ''
    il, ml = (ch.get('inst') or [{}])[-1].get('d', ''), (ch.get('margin') or [{}])[-1].get('d', '')
    ms_missing = (ch.get('margin') or [{}])[-1].get('s') is None
    check(tag + '融資融券落後一天時有標示', ('晚上 9 點' in lag) if (ml and il and ml < il) else (('融券餘額尚未取得' in lag) if ms_missing else lag == ''), lag or '（無標示）')
    # 融券缺值時不可算出假的增減（缺值不能被當成 0）
    r1 = await pg.eval_on_selector_all('#marginTbl tr:nth-child(2) td', 'es=>es.map(e=>e.textContent)')
    if ms_missing:
        check(tag + '融券缺值時餘額與增減都顯示「—」', len(r1) == 6 and r1[4] == '—' and r1[5] == '—', ' | '.join(r1))
    else:
        check(tag + '融券增減有數值', len(r1) == 6 and r1[5] != '—', ' | '.join(r1))
    # 手機字體縮小後，三張籌碼表的自然寬度要留至少 16px 餘裕（之後加欄位前先看這項）
    for tid in ('instTbl', 'marginTbl', 'futTbl'):
        nw = await pg.eval_on_selector(f'#{tid}', 'e=>{e.style.width="max-content"; var w=e.getBoundingClientRect().width; e.style.width=""; return [Math.round(w), e.parentNode.clientWidth];}')
        check(tag + f'{tid} 在 390px 仍有 16px 以上餘裕', nw[0] <= nw[1] - 16, f'{nw[0]}/{nw[1]}px')
    # 融資融券、外資台指期表格：日期右邊加上同一日期的加權收盤
    for tid in ('marginTbl', 'futTbl'):
        hd = await pg.eval_on_selector_all(f'#{tid} tr:first-child th', 'es=>es.map(e=>e.textContent)')
        rows_ = await pg.eval_on_selector_all(f'#{tid} tr', 'rs=>rs.slice(1).map(r=>[r.cells[0].textContent, r.cells[1].textContent])')
        exp_ = await pg.evaluate("rs=>rs.map(r=>{ var d=(window.__twMD||'')+r[0]; return r; })", rows_)
        okc = []
        for d_, v_ in rows_:
            full = await pg.evaluate("md=>{ var y=new Date().getFullYear(); var c=null; [y, y-1].forEach(function(yy){ var x=window.__twCloseOf(yy+'-'+md.replace('/','-')); if(c==null&&x!=null) c=x; }); return c; }", d_)
            okc.append((v_ == '—') if full is None else (v_ == f'{round(full):,}'))
        check(tag + f'{tid}：日期右邊有同一日期的加權收盤', len(hd) > 1 and hd[1] == '加權收盤' and rows_ and all(okc) and any(v != '—' for _, v in rows_), ' / '.join(f'{d}:{v}' for d, v in rows_[:3]))
    # 融資餘額、融資維持率圖：副座標（右軸）加上加權收盤
    for cid, rid in (('mgChart', 'mgRead'), ('maintChart', 'maintRead')):
        y2 = await pg.eval_on_selector_all(f'#{cid} .y2t', 'es=>es.length')
        ln = await pg.eval_on_selector_all(f'#{cid} .y2line', 'es=>es.length')
        rd = await pg.inner_text('#' + rid)
        check(tag + f'{cid}：副座標有加權收盤線與刻度、讀數含收盤', y2 >= 2 and ln == 1 and '收盤' in rd, f'刻度 {y2}、{rd[-20:]}')
    # 390px 寬度：三張籌碼表不需左右滑動就能看完所有欄位
    for tid in ('instTbl', 'marginTbl', 'futTbl'):
        sw_ = await pg.eval_on_selector(f'#{tid}', 'e=>[e.scrollWidth, e.parentNode.clientWidth]')
        check(tag + f'{tid} 在 390px 寬度完整顯示', sw_[0] <= sw_[1] + 1, f'{sw_[0]}/{sw_[1]}px')
    asof = await pg.inner_text('#asof')
    check(tag + '指數卡片標示資料時間', ('抓取於' in asof) if mode == 'live' else ('快照時間 ' + SNAP['updated'] in asof), asof)
    # 週末／盤前休市說明
    tw_ = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
    mk = (await pg.inner_text('#mktNote')).strip() if await pg.is_visible('#mktNote') else ''
    tdl_ = last['d'][5:].replace('-', '/')
    if tw_.weekday() >= 5:
        check(tag + '週末顯示休市說明與最近交易日', '休市' in mk and tdl_ in mk and ('週六' if tw_.weekday() == 5 else '週日') in mk, mk)
    elif tw_.hour < 9 and last['d'] != tw_.strftime('%Y-%m-%d'):
        check(tag + '盤前顯示尚未開盤說明', '尚未開盤' in mk and tdl_ in mk, mk)
    else:
        check(tag + '交易日不顯示休市說明', '休市' not in mk, mk or '（無）')
    # 國定假日休市說明（用固定日期呼叫頁面的判斷函式）
    hn = await pg.evaluate("window.__twMktNote({date:'2026-12-25',wd:'Fri',mins:600}, '2026-12-24')")
    check(tag + '國定假日（12/25 行憲紀念日）顯示休市說明', '休市' in hn and '行憲紀念日' in hn and '12/24（週四）' in hn, hn)
    wn = await pg.evaluate("window.__twMktNote({date:'2026-12-24',wd:'Thu',mins:600}, '2026-12-24')")
    check(tag + '一般交易日盤中不顯示休市說明', wn == '', wn or '（無）')
    pn = await pg.evaluate("window.__twMktNote({date:'2026-12-28',wd:'Mon',mins:480}, '2026-12-24')")
    check(tag + '假日後盤前顯示尚未開盤', '尚未開盤' in pn and '12/24' in pn, pn)
    sn = await pg.evaluate("[window.__twMktNote({date:'2026-11-24',wd:'Tue',mins:600}, '2026-11-23'), window.__twMktNote({date:'2026-11-24',wd:'Tue',mins:900}, '2026-11-23')]")
    check(tag + '交易日盤中畫面仍是前一交易日時標示非今日', all('非今日' in s and '11/23（週一）' in s and '休市' not in s for s in sn), ' / '.join(sn))
    yn = await pg.evaluate("window.__twMktNote({date:'2027-01-01',wd:'Fri',mins:600}, '2026-12-31')")
    check(tag + '2027 元旦顯示休市說明', '休市' in yn and '元旦' in yn and '12/31（週四）' in yn, yn)
    cn = await pg.evaluate("window.__twMktNote({date:'2027-02-04',wd:'Thu',mins:600}, '2027-02-01')")
    check(tag + '2027 春節休市（證交所 116 年開休市日）顯示休市說明', '休市' in cn and '春節' in cn and '02/01（週一）' in cn, cn)
    h27 = set(re.findall(r"'(2027-\d{2}-\d{2})':", re.search(r'var HOLIDAYS=\{(.*?)\};', src).group(1)))
    need27 = {'2027-01-01','2027-02-02','2027-02-03','2027-02-04','2027-02-05','2027-02-08','2027-02-09','2027-02-10','2027-03-01','2027-04-05','2027-04-06','2027-04-30','2027-06-09','2027-09-15','2027-09-28','2027-10-11','2027-10-25','2027-12-24','2027-12-31'}
    check(tag + 'HOLIDAYS 含 2027 全年休市日 19 天且都不是週末', h27 == need27 and all(datetime.date.fromisoformat(x).weekday() < 5 for x in h27), str(sorted(h27 ^ need27)))

    # 最上方：台股目前走勢分析
    otag = await pg.inner_text('#olkTag')
    check(tag + '走勢分析：顯示綜合判斷', otag in ('偏多', '震盪偏多', '區間震盪', '震盪偏空', '偏空'), otag)
    olis = await pg.eval_on_selector_all('#olkList li', 'es=>es.map(e=>e.querySelector(".k").textContent+"|"+e.querySelector(".s").textContent)')
    ks = [x.split('|')[0] for x in olis]
    check(tag + '走勢分析：列出今日、均線、近一個月、外資現貨、外資期貨、融資維持率 6 項', ks == ['今日', '均線位置', '近一個月', '外資現貨', '外資期貨', '融資維持率'], ','.join(ks))
    if mode != 'live':
        tday = next((x for x in await pg.eval_on_selector_all('#olkList li .t', 'es=>es.map(e=>e.textContent)')), '')
        check(tag + '走勢分析：盤中快照標「盤中暫報」、收盤快照標「收」', ('盤中暫報' in tday) if '盤中' in str(SNAP.get('status', '')) else (' 收 ' in tday and '暫報' not in tday), tday)
    mts_ = SNAP.get('chips', {}).get('maint', [])
    if len(mts_) >= 2:
        tmt = next((x for x in await pg.eval_on_selector_all('#olkList li', 'es=>es.map(e=>e.querySelector(".k").textContent+"|"+e.querySelector(".t").textContent)') if x.startswith('融資維持率|')), '')
        dv_ = mts_[-1]['r'] - mts_[-2]['r']
        check(tag + '走勢分析：融資維持率附較前一筆增減（個百分點）', ('較 ' + mts_[-2]['d'][5:].replace('-', '/')) in tmt and f'{abs(dv_):.2f} 個百分點' in tmt and '追繳線 120%' in tmt, tmt)
    check(tag + '走勢分析：每項都有偏多／偏空／中性標示', all(x.split('|')[1] in ('偏多', '偏空', '中性') for x in olis), str(len(olis)))
    osc = await pg.inner_text('#olkScore')
    np_ = sum(1 for x in olis if x.endswith('偏多')); nn_ = sum(1 for x in olis if x.endswith('偏空'))
    sc_ = np_ - nn_
    exp_ = ('偏多' if sc_ >= 3 else '震盪偏多') if sc_ > 0 else (('偏空' if sc_ <= -3 else '震盪偏空') if sc_ < 0 else '區間震盪')
    check(tag + '走勢分析：偏多／偏空項數與判斷一致', f'{np_} 項偏多、{nn_} 項偏空' in osc and otag == exp_, f'{osc}｜{otag}')
    ov = await pg.inner_text('#olkView')
    check(tag + '走勢分析：顯示排程觀察與時間', ('排程觀察' in ov and SNAP['view']['asof'] in ov) if SNAP.get('view') else True, ov[:40])
    nws = SNAP.get('news', {}).get('items', [])
    nli = await pg.eval_on_selector_all('#olkNews > ul > li', 'es=>es.map(e=>e.querySelector(".s").textContent+"|"+e.querySelector("small").textContent)')
    check(tag + '消息面：國內外新聞、政策、能源逐項顯示', len(nli) == len(nws) and len(nws) >= 3, f'{len(nli)} 則')
    grps = await pg.eval_on_selector_all('#olkNews .grp', 'es=>es.map(e=>e.textContent)')
    check(tag + '消息面：分成國內、國際、能源三組', grps == ['國內新聞與政策', '國際新聞與政策', '能源'], ','.join(grps))
    check(tag + '消息面：每則有利多／利空／中性與日期來源', all(x.split('|')[0] in ('利多', '利空', '中性') and '｜' in x.split('|', 1)[1] for x in nli), str(nli[:1]))
    nh = await pg.inner_text('#olkNews h3')
    nu = sum(1 for x in nws if x['dir'] == '利多'); nd = sum(1 for x in nws if x['dir'] == '利空')
    check(tag + '消息面：標題顯示整理時間與利多利空項數', SNAP['news']['asof'] in nh and f'{nu} 項利多、{nd} 項利空' in nh, nh)
    nnew = sum(1 for x in nws if x.get('new'))
    nbad = await pg.eval_on_selector_all('#olkNews .nw', 'es=>es.length')
    check(tag + '消息面：本輪新增的消息有「新」標記且標題顯示新增則數', nbad == nnew and ((f'本輪新增 {nnew} 則' in nh) if nnew else ('本輪新增' not in nh)), f'{nbad}/{nnew}')
    esr = await pg.evaluate("window.__twEsc('<b>A&B\"</b>')")
    check(tag + '消息面：快照文字會跳脫 HTML 特殊字元', esr == '&lt;b&gt;A&amp;B&quot;&lt;/b&gt;', esr)
    nwr = await pg.eval_on_selector('#olkNews', 'e=>e.getBoundingClientRect().right')
    check(tag + '消息面：390px 內完整顯示', nwr <= 390, f'right={nwr:.0f}')
    otag2 = await pg.evaluate("""(()=>{ var s=document.getElementById('olkScore').textContent; return s; })()""")
    check(tag + '消息面：不列入 6 項自動判斷', '依 6 項指標' in otag2, otag2)
    otop = await pg.eval_on_selector('#outlook', 'e=>e.getBoundingClientRect().top')
    mtb = await pg.eval_on_selector('#maintChart', 'e=>e.getBoundingClientRect().bottom')
    stop_ = await pg.eval_on_selector('#src', 'e=>e.getBoundingClientRect().top')
    check(tag + '走勢分析：位在融資維持率圖之後、資料來源之前', mtb < otop < stop_, f'{mtb:.0f} < {otop:.0f} < {stop_:.0f}')
    navs = await pg.eval_on_selector_all('nav a', 'es=>es.map(e=>e.getAttribute("href"))')
    check(tag + '走勢分析：導覽列排在「分析」後面', navs.index('#outlook') == navs.index('#ana') + 1, ','.join(navs))
    h2o = await pg.inner_text('#outlook h2')
    check(tag + '走勢分析：標題為「台股目前走勢分析」', h2o == '台股目前走勢分析', h2o)
    # 未來消息面影響評估
    NW = SNAP.get('news', {})
    nup = sum(1 for x in NW.get('items', []) if x['dir'] == '利多'); ndn = sum(1 for x in NW.get('items', []) if x['dir'] == '利空')
    net = nup - ndn
    exp_t = '偏多' if net >= 3 else '略偏多' if net >= 1 else '偏空' if net <= -3 else '略偏空' if net <= -1 else '中性'
    nvt = await pg.inner_text('#nevTag'); nvs = await pg.inner_text('#nevScore')
    check(tag + '消息面評估：傾向與利多利空則數一致', nvt == exp_t and f'{nup} 利多、{ndn} 利空' in nvs, f'{nvt}｜{nvs}')
    ncls = await pg.eval_on_selector('#nevTag', 'e=>e.className')
    check(tag + '消息面評估：傾向紅多綠空配色', ('up' in ncls) if '多' in nvt else ('down' in ncls) if '空' in nvt else ('flat' in ncls), ncls)
    tl = await pg.evaluate("[5,2,0,-1,-4].map(n=>window.__twNewsTilt(n>0?n:0, n<0?-n:0)).join(',')")
    check(tag + '消息面評估：傾向規則正確', tl == '偏多,略偏多,中性,略偏空,偏空', tl)
    if NW.get('eval', {}).get('text'):
        nvx = await pg.inner_text('#nevText')
        check(tag + '消息面評估：顯示排程評估文字與時間', NW['eval']['text'][:10] in nvx and NW['asof'] in nvx, nvx[-30:])
    nupc = await pg.eval_on_selector_all('#nevUp li', 'es=>es.map(e=>e.querySelector(".k").textContent+"|"+e.querySelector(".s").textContent)')
    check(tag + '消息面評估：未來已排定事件逐項顯示日期與方向', len(nupc) == len(NW.get('upcoming', [])) and all(x.split('|')[1] in ('利多', '利空', '中性') for x in nupc), str(nupc))
    nvr = await pg.eval_on_selector('#newsEval', 'e=>e.getBoundingClientRect().right')
    check(tag + '消息面評估：390px 內完整顯示', nvr <= 390, f'right={nvr:.0f}')
    ow = await pg.eval_on_selector('#olkCard', 'e=>e.getBoundingClientRect().right')
    check(tag + '走勢分析：390px 內完整顯示', ow <= 390, f'right={ow:.0f}')
    # 加權指數上方的更新頻率說明
    fq = await pg.inner_text('#freqNote')
    check(tag + '更新頻率：加權指數上方說明每交易日 07:30 與盤中 30 秒', '每交易日 07:30' in fq and '16:30' not in fq and '5 小時' not in fq and '30 秒' in fq and re.search(r'下次約 \d{2}/\d{2}（週.）\d{2}:\d{2}', fq), fq[-40:])
    ftop = await pg.eval_on_selector('#freqNote', 'e=>e.getBoundingClientRect().top')
    htop = await pg.eval_on_selector('#hero', 'e=>e.getBoundingClientRect().top')
    check(tag + '更新頻率：說明在加權指數卡片上方', ftop < htop, f'{ftop:.0f} < {htop:.0f}')
    ns = await pg.evaluate("""[window.__twNextSnap({date:'2026-11-23',mins:1341}), window.__twNextSnap({date:'2026-11-27',mins:1341}), window.__twNextSnap({date:'2026-12-24',mins:1341}), window.__twNextSnap({date:'2026-11-24',mins:600})]""")
    got = [(x['d'], x['hm']) for x in ns]
    check(tag + '更新頻率：下次快照時間正確（跨日、跨週末、跳過 12/25）', got == [('2026-11-24', '07:30'), ('2026-11-30', '07:30'), ('2026-12-28', '07:30'), ('2026-11-25', '07:30')], str(got))
    dv = await pg.evaluate("[window.__twDiff(-97863,-99219), window.__twDiff(null,-99219), window.__twDiff(-97863,null)]")
    check(tag + '籌碼增減缺值時回傳空值（台指期／融資融券共用）', dv[0] == 1356 and dv[1] is None and dv[2] is None, str(dv))
    nd = await pg.evaluate("[window.__twNextDelay(true,false,true), window.__twNextDelay(false,false,true), window.__twNextDelay(false,true,true), window.__twNextDelay(true,false,false), window.__twNextDelay(false,false,false)]")
    check(tag + '盤中自動更新排程（即時 30 秒、暫時斷線 60 秒重試、禁止連外與盤後不排程）', nd == [30000, 60000, 0, 0, 0], str(nd))
    if mode == 'fail':
        hol_ = set(re.findall(r"'(\d{4}-\d{2}-\d{2})':", re.search(r'var HOLIDAYS=\{(.*?)\};', src).group(1)))
        nw_ = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=8)))
        sess_ = nw_.weekday() < 5 and nw_.strftime('%Y-%m-%d') not in hol_ and 540 <= nw_.hour * 60 + nw_.minute <= 810
        mt0 = await pg.inner_text('#modeText')
        check(tag + '暫時斷線時說明重試方式（盤中每分鐘自動重試／盤後按重新整理）', ('每分鐘會自動重試' in mt0) if sess_ else ('可按「重新整理」再試' in mt0), mt0)
    mt = await pg.inner_text('#modeText')
    if mode == 'csp':
        check(tag + '在 Claude App 環境說明「不能連外」而不是「連線失敗」', '不能連外' in mt and '失敗' not in mt, mt)
    if mode == 'fail':
        check(tag + '斷線時提示可重試', '連不上' in mt, mt)
    check(tag + '快照有標示時間', mode == 'live' or SNAP['updated'] in mt, mt)

    # 重新整理按鈕位置：在頁面最上方（標題列）
    rb = await pg.eval_on_selector('#refreshBtn', 'e=>{const r=e.getBoundingClientRect();return [r.top, r.right]}')
    check(tag + '重新整理按鈕位於頁面最上方', rb[0] < 100 and rb[1] <= 390, f'top={rb[0]:.0f}')

    # 分析圖表
    ns = await pg.eval_on_selector_all('#anaStats .stat', 'es=>es.length')
    check(tag + '分析：統計卡片有顯示', ns >= 6, f'{ns} 張')
    mp = await pg.eval_on_selector_all('#maChart svg path', 'es=>es.length')
    check(tag + '分析：均線圖有收盤＋兩條均線', mp >= 3, f'{mp} 條')
    ir = await pg.eval_on_selector_all('#instChart svg rect', 'es=>es.length')
    idots = await pg.eval_on_selector_all('#instChart svg circle', 'es=>es.length')
    check(tag + '分析：三大法人長條圖有資料', ir >= 10 and idots >= 4, f'{ir} 段、{idots} 點')
    fr = await pg.eval_on_selector_all('#futChart svg rect', 'es=>es.length')
    check(tag + '分析：期貨淨口數長條圖有資料', fr >= 4, f'{fr} 根')
    fills = await pg.eval_on_selector_all('#futChart svg rect', 'es=>es.map(e=>e.getAttribute("fill"))')
    fu, fd = fills.count('var(--up)'), fills.count('var(--down)')
    fdiff = [b2['n'] - a2['n'] for a2, b2 in zip(ch.get('fut', [])[:-1], ch.get('fut', [])[1:])][-10:]
    check(tag + '分析：期貨日增減長條紅漲綠跌', fu == sum(1 for x in fdiff if x > 0) and fd == sum(1 for x in fdiff if x < 0), f'紅 {fu}／綠 {fd}')
    frd = await pg.inner_text('#futRead')
    check(tag + '分析：期貨讀數同時顯示增減與當日淨口數', '增減' in frd and '當日淨口數' in frd and '口' in frd, frd)
    mg = await pg.eval_on_selector_all('#mgChart svg circle', 'es=>es.length')
    check(tag + '分析：融資餘額圖有資料', mg >= 4, f'{mg} 點')
    mt_ = ch.get('maint', [])[-10:]
    mtn = await pg.eval_on_selector_all('#maintChart svg circle', 'es=>es.length')
    check(tag + '分析：融資維持率圖有資料', mtn == len(mt_) and mtn >= 4, f'{mtn} 點')
    refy = await pg.eval_on_selector_all('#maintChart svg line.ref', 'es=>es.length')
    check(tag + '分析：融資維持率圖有 120% 追繳參考線', refy == 1, f'{refy} 條')
    rlbl = await pg.eval_on_selector_all('#maintChart svg text.reflbl', 'es=>es.map(e=>e.textContent)')
    msub = await pg.inner_text('#maintSub')
    check(tag + '分析：追繳參考線標示 120% 且說明文字一致', rlbl == ['追繳 120%'] and '120%' in msub and '130%' in msub, f'{rlbl}｜{msub[-40:]}')
    mtr = await pg.inner_text('#maintRead')
    lastm = mt_[-1]
    check(tag + '分析：融資維持率讀數顯示最新日期、百分比與增減', lastm['d'][5:].replace('-', '/') in mtr and f"{lastm['r']:.2f}%" in mtr and '個百分點' in mtr, mtr)
    mtnote = await pg.inner_text('#maintNote')
    check(tag + '分析：融資維持率標示資料來源與日期', '快照' in mtnote and lastm['d'][5:].replace('-', '/') in mtnote, mtnote)
    exp_src = lastm.get('src') or '玩股網整理'
    check(tag + '分析：融資維持率最新一筆標示實際來源', exp_src in mtnote, f'預期「{exp_src}」｜{mtnote}')
    mgl = await pg.eval_on_selector('#maintNote', 'e=>e.dataset.mg||""')
    lag_ok = (('融資餘額已更新到 ' + mgl[5:].replace('-', '/') in mtnote and '尚未取得' in mtnote) if (mgl and mgl > lastm['d']) else ('尚未取得' not in mtnote))
    check(tag + '分析：融資餘額比維持率新時標示維持率尚未取得', lag_ok, f'融資 {mgl}／維持率 {lastm["d"]}')
    mw = await pg.eval_on_selector('#maintChart svg', 'e=>e.getBoundingClientRect().right')
    check(tag + '分析：融資維持率圖在 390px 內', mw <= 390, f'right={mw:.0f}')
    # 走勢圖：點圖或滑動可查不同日期／時間的數值
    for cid, rid, pat in ((('intra', 'intraRead', r'\d{2}:\d{2}'),) if mode == 'live' else ()) + (('daily', 'dailyRead', r'\d{2}/\d{2}'),):
        r0 = await pg.inner_text('#' + rid)
        await pg.locator(f'#{cid} svg').scroll_into_view_if_needed()
        box = await pg.locator(f'#{cid} svg').bounding_box()
        await pg.mouse.click(box['x'] + box['width'] * 0.25, box['y'] + box['height'] * 0.5)
        await pg.wait_for_timeout(100)
        r1 = await pg.inner_text('#' + rid)
        gd = await pg.eval_on_selector(f'#{cid} .guide', 'e=>e.style.display')
        dd = await pg.eval_on_selector(f'#{cid} .gdot', 'e=>e.style.display')
        check(tag + f'走勢：{cid} 預設顯示最新一點數值', re.match(pat, r0) and ('收盤' in r0 or '加權' in r0), r0[:40])
        check(tag + f'走勢：點 {cid} 會切換{"時間" if cid == "intra" else "日期"}數值並顯示參考線', r1 != r0 and re.match(pat, r1) and gd != 'none' and dd != 'none', f'{r0[:14]} → {r1[:14]}')
        if cid == 'daily':
            check(tag + '走勢：近一個月讀數含漲跌與匯率', re.search(r'[+−][\d,]+\.\d{2}（[+−]', r1) and ('美元兌台幣' in r1), r1[:60])
        await pg.mouse.move(5, 5); await pg.wait_for_timeout(100)
        r2 = await pg.inner_text('#' + rid)
        gd2 = await pg.eval_on_selector(f'#{cid} .guide', 'e=>e.style.display')
        check(tag + f'走勢：離開 {cid} 回到最新一點並隱藏參考線', r2 == r0 and gd2 == 'none', r2[:14])
    for cid, rid in (('maChart', 'maRead'), ('instChart', 'instRead'), ('futChart', 'futRead'), ('mgChart', 'mgRead'), ('maintChart', 'maintRead')):
        r0 = await pg.inner_text('#' + rid)
        await pg.locator(f'#{cid} svg').scroll_into_view_if_needed()
        box = await pg.locator(f'#{cid} svg').bounding_box()
        await pg.mouse.click(box['x'] + box['width'] * 0.2, box['y'] + box['height'] * 0.5)
        await pg.wait_for_timeout(100)
        r1 = await pg.inner_text('#' + rid)
        gd = await pg.eval_on_selector(f'#{cid} .guide', 'e=>e.style.display')
        check(tag + f'分析：點 {cid} 會切換日期數值', r1 != r0 and re.match(r'\d{2}/\d{2}', r1) and gd != 'none', f'{r0[:12]} → {r1[:12]}')
    # 分析圖遇到缺值：線圖斷開、不畫點；長條圖不畫該根；讀數顯示「—」
    nul = await pg.evaluate("""()=>{
      var R=[{d:'2026-11-17',m:5087.21},{d:'2026-11-18',m:null},{d:'2026-11-19',m:4843.68},{d:'2026-11-20',m:4352.27}];
      window.__twChart('mgChart','mgRead',R,'m',{bar:false,color:'var(--c2)',dig:0,unit:' 億',label:'融資'});
      var c=document.querySelectorAll('#mgChart svg circle').length, d=document.querySelector('#mgChart svg path[stroke-linejoin]').getAttribute('d');
      var B=[{d:'2026-11-18',dn:120},{d:'2026-11-19',dn:null},{d:'2026-11-20',dn:-80}];
      window.__twChart('futChart','futRead',B,'dn',{bar:true,signColor:true,dig:0,unit:' 口',label:'增減'});
      var r=document.querySelectorAll('#futChart svg rect[rx]').length;
      var bx=document.querySelector('#mgChart svg').getBoundingClientRect();
      return {c:c,d:d,r:r,bx:[bx.x,bx.y,bx.width,bx.height]};
    }""")
    check(tag + '分析：融資缺值時不畫點、線段斷開', nul['c'] == 3 and nul['d'].count('M') == 2 and 'NaN' not in nul['d'], f"{nul['c']} 點、{nul['d'].count('M')} 段")
    check(tag + '分析：期貨增減缺值時不畫長條', nul['r'] == 2, f"{nul['r']} 根")
    bx = nul['bx']
    await pg.mouse.click(bx[0] + bx[2] * 0.38, bx[1] + bx[3] * 0.5)
    await pg.wait_for_timeout(100)
    mrd = await pg.inner_text('#mgRead')
    check(tag + '分析：缺值那天讀數顯示「—」且不算增減', '11/18' in mrd and '—' in mrd and '增減' not in mrd, mrd)
    await pg.evaluate('window.__twReAna()')
    mg2 = await pg.eval_on_selector_all('#mgChart svg circle', 'es=>es.length')
    check(tag + '分析：重畫後恢復正常資料', mg2 == mg, f'{mg2} 點')
    await pg.evaluate('window.scrollTo(0,0)')

    # 重新整理按鈕
    before = calls['n']
    await pg.click('#refreshBtn')
    await pg.wait_for_timeout(1500)
    toast = await pg.inner_text('#toast')
    if mode != 'csp':
        check(tag + '重新整理：按得下去且有發出請求', calls['n'] > before, f'{calls["n"] - before} 個請求')
    check(tag + '重新整理：有回饋訊息', ('已更新' in toast) if mode == 'live' else ('快照' in toast), toast)
    check(tag + '重新整理：按鈕恢復可按', await pg.is_enabled('#refreshBtn'))
    lc = await pg.inner_text('#lastChk')
    exp = '（即時）' if mode == 'live' else ('不能連外' if mode == 'csp' else '未連上')
    check(tag + '重新整理：旁邊顯示「上次檢查 HH:MM」與結果', re.search(r'上次檢查 \d{2}:\d{2}', lc) and exp in lc, lc)

    # 迭代紀錄只保留最新兩天，舊紀錄在 Notion 備查
    LOGD = sorted({re.search(r'\d{4}-\d{2}-\d{2}', e['time']).group(0) for e in LOG}, reverse=True)
    check(tag + '迭代紀錄：只保留最新兩天', len(LOGD) <= 2, ','.join(LOGD))
    arh = await pg.eval_on_selector('#logArchive a', 'e=>e.href')
    art = await pg.inner_text('#logArchive')
    check(tag + '迭代紀錄：有 Notion 備查連結與說明', 'notion' in arh and '最新兩天' in art, arh)
    # 導覽列
    # 勝率區塊（從台股走勢模擬搬來；每交易日 07:30 盤前一版）
    if SNAP.get('win'):
        W = SNAP['win']
        check(tag + '勝率：區塊顯示且導覽列排在「走勢分析」後面', not await pg.eval_on_selector('#win', 'e=>e.hidden') and navs.index('#win') == navs.index('#outlook') + 1, ','.join(navs))
        wl = await pg.eval_on_selector_all('#winList .it', 'es=>es.map(e=>e.querySelector("b").textContent+"|"+e.querySelector(".pct").textContent)')
        check(tag + '勝率：列出 0050、00878、8086 三檔與百分比', len(wl) == len(W['items']) == 3 and all(re.match(r'\d{1,3}%$', x.split('|')[1]) for x in wl) and [x.split()[0] for x in wl] == ['0050', '00878', '8086'], ' / '.join(wl))
        wv = await pg.inner_text('#winVer')
        check(tag + '勝率：標示盤前或盤後版本與時間', ('盤前' in wv or '盤後' in wv) and W['asof'] in wv, wv)
        wn = await pg.inner_text('#winNote')
        check(tag + '勝率：說明含「推算」定義與不構成投資建議', '不構成投資建議' in wn and '勝率' in wn, wn[:30])
        ww = await pg.eval_on_selector('#winCard', 'e=>e.getBoundingClientRect().right')
        check(tag + '勝率：390px 內完整顯示', ww <= 390, f'right={ww:.0f}')
        hid = await pg.evaluate("()=>{ window.__twWin(null); var h=document.getElementById('win').hidden; window.__twWin({ver:'盤前版',asof:'2026-11-25 07:30',hold:'12/19',items:[{k:'0050 元大台灣50',p:60,now:'1',range:'2'}],note:'x',prev:{ver:'盤後版',asof:'2026-11-24 16:30',p:{'0050':67}}}); var r=[h, document.getElementById('winPrev').textContent, document.getElementById('winNote').textContent]; window.__twWin(%s); return r; }" % json.dumps(W, ensure_ascii=False))
        check(tag + '勝率：缺資料時隱藏、有前一版時顯示比較、說明自動補免責', hid[0] is True and '前一版（盤後版 2026-11-24 16:30）：0050 67%' in hid[1] and '不構成投資建議' in hid[2], str(hid))
        sc_ = await pg.evaluate("()=>{ var e=document.getElementById('winSc'); var a=[e.hidden,e.textContent]; window.__twWin({ver:'盤前版',asof:'x',hold:'1/8',items:[{k:'0050 元大台灣50',p:50,now:'1',range:'2'}],note:'x'}); a.push(e.hidden); window.__twWin(%s); return a; }" % json.dumps(W, ensure_ascii=False))
        if W.get('sc'):
            check(tag + '勝率：三情境摘要顯示三項且機率合計 100%', (not sc_[0]) and sc_[1].count('%') == 3 and sum(s['p'] for s in W['sc']) == 100 and all(s['k'] in sc_[1] for s in W['sc']), sc_[1])
        check(tag + '勝率：缺 sc 欄位時三情境摘要隱藏', sc_[2] is True, str(sc_))
        scp = await pg.evaluate("()=>{ var e=document.getElementById('winSc'); var b={ver:'盤前版',asof:'x',hold:'1/8',items:[{k:'0050 元大台灣50',p:50,now:'1',range:'2'}],note:'x',sc:[{k:'樂觀',p:30},{k:'基準',p:45},{k:'悲觀',p:25}]}; window.__twWin(b); var a=[e.textContent]; b.prev={ver:'盤前版',asof:'y',p:{'0050':51},sc:[{k:'樂觀',p:28},{k:'基準',p:47},{k:'悲觀',p:25}]}; window.__twWin(b); a.push(e.textContent); window.__twWin(%s); return a; }" % json.dumps(W, ensure_ascii=False))
        check(tag + '勝率：無前版三情境時不標示變化', '較前版' not in scp[0], scp[0])
        check(tag + '勝率：三情境標示較前版變化（+2／−2／±0）', '樂觀 30% 較前版 +2' in scp[1] and '基準 45% 較前版 −2' in scp[1] and '悲觀 25% 較前版 ±0' in scp[1], scp[1])
        po_ = await pg.inner_text('#winPrev')
        if W.get('prev') and W['prev'].get('p'):
            order_ = [w['k'].split(' ')[0] for w in W['items'] if w['k'].split(' ')[0] in W['prev']['p']]
            pos_ = [po_.find(k + ' ') for k in order_]
            check(tag + '勝率：前一版比較依卡片順序排列（0050→00878→8086）', all(x >= 0 for x in pos_) and pos_ == sorted(pos_), po_)
        hp_ = await pg.evaluate("()=>{ var b={ver:'盤前版',asof:'x',hold:'1/15',items:[{k:'0050 元大台灣50',p:50,now:'1',range:'2'}],note:'x',prev:{ver:'盤前版',asof:'y',hold:'1/8',p:{'0050':56}}}; window.__twWin(b); var a=[document.getElementById('winPrev').textContent]; b.prev.hold='1/15'; window.__twWin(b); a.push(document.getElementById('winPrev').textContent); window.__twWin(%s); return a; }" % json.dumps(W, ensure_ascii=False))
        check(tag + '勝率：前版持有到期日不同時加註、相同時不加註', '前版持有到 1/8，本版改為 1/15' in hp_[0] and '前版持有到' not in hp_[1], str(hp_))
        wd = await pg.evaluate("()=>{ window.__twWin({ver:'盤前版',asof:'2026-12-03 07:40',hold:'12/31',items:[{k:'0050 元大台灣50',p:60,now:'97.30（12/2 收盤）',range:'r'},{k:'00878 國泰永續高股息',p:57,now:'29.54（12/2 收盤）',range:'r'},{k:'8086 宏捷科',p:56,now:'95.10（12/1 收盤）',range:'r'}],note:'x',prev:{ver:'盤前版',asof:'2026-12-02 07:48',p:{'0050':59,'00878':57,'8086':55}}}); var its=[].slice.call(document.querySelectorAll('#winList .it')); var r=its.map(function(e){ var d=e.querySelector('.dlt'), b=e.querySelector('.dd'); return (d?d.textContent:'')+'|'+(b?b.textContent:''); }); window.__twWin(%s); return r; }" % json.dumps(W, ensure_ascii=False))
        check(tag + '勝率：各檔顯示較前版增減，現價日期不同的檔自動加註', len(wd) == 3 and wd[0] == '較前版 +1|' and wd[1] == '較前版 ±0|' and wd[2].startswith('較前版 +1|') and '12/1' in wd[2] and '12/2' in wd[2], str(wd))
    # 美股收盤卡（依使用者要求加入；資料來自快照 us 欄位）
    if SNAP.get('us'):
        US = SNAP['us']
        ui = await pg.eval_on_selector_all('#usGrid .u', 'es=>es.map(e=>e.querySelector(".k").textContent)')
        ua = await pg.inner_text('#usAsof')
        check(tag + '美股卡：顯示 7 項與資料日期', not await pg.eval_on_selector('#usBox', 'e=>e.hidden') and len(ui) == len(US['items']) == 7 and US['asof'] in ua, ' / '.join(ui) + '｜' + ua)
        pos = await pg.evaluate("()=>{var o=document.getElementById('otcBox').getBoundingClientRect().bottom,u=document.getElementById('usBox').getBoundingClientRect(),t=document.getElementById('trend').getBoundingClientRect().top;return [o<=u.top+1,u.bottom<=t];}")
        check(tag + '美股卡：位於櫃買之後、走勢之前', all(pos), str(pos))
        cc = await pg.eval_on_selector_all('#usGrid .u .d', 'es=>es.map(e=>e.className)')
        exp = [('up' if isinstance(x['d'], (int, float)) and x['d'] > 0 else 'down' if isinstance(x['d'], (int, float)) and x['d'] < 0 else None) for x in US['items']]
        check(tag + '美股卡：紅漲綠跌', all(e is None or e in c for e, c in zip(exp, cc)), str(cc))
        uw = await pg.evaluate("()=>{var b=document.getElementById('usBox'),r=b.getBoundingClientRect();return [r.right,b.scrollWidth,b.clientWidth,document.documentElement.scrollWidth];}")
        check(tag + '美股卡：390px 不溢出', uw[0] <= 390 and uw[1] <= uw[2] + 1 and uw[3] <= 390, str(uw))
        if US.get('night'):
            nt = await pg.inner_text('#usNight')
            check(tag + '美股卡：顯示台指期夜盤', '夜盤' in nt and len(nt) > 6, nt[:30])
        un = await pg.evaluate("()=>{ var e=document.getElementById('usNote'); return [e.hidden, e.textContent]; }")
        if US.get('note'):
            check(tag + '美股卡：顯示休市／交易提醒', un[0] is False and US['note'] in un[1], str(un))
        else:
            auto = await pg.evaluate("()=>window.__twUSHol((function(){var p=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Taipei'}).format(new Date());return p;})())")
            check(tag + '美股卡：無提醒時隱藏提醒列（遇美股休市日則自動標示）', un[0] is (not auto), str(un) + '｜' + auto)
        hol = await pg.evaluate("()=>[window.__twUSHol('2026-11-27'), window.__twUSHol('2026-11-26'), window.__twUSHol('2027-03-29'), window.__twUSHol('2026-11-30'), window.__twUSHol(''), window.__twUSHol('2026-12-28'), window.__twUSHol('2026-12-25'), window.__twUSHol('2026-12-01')]")
        check(tag + '美股卡：美股休市日自動判斷（感恩節隔天標示、週一回看週五）', '11/26' in hol[0] and '感恩節' in hol[0] and hol[1] == '' and '3/26' in hol[2] and hol[4] == '' and '12/25' in hol[5] and '休市' in hol[5], str(hol))
        check(tag + '美股卡：提前收盤日自動標示（週一回看 11/27、12/24 平安夜）', '11/27' in hol[3] and '提前' in hol[3] and '休市' not in hol[3] and '12/24' in hol[6] and '提前' in hol[6] and hol[7] == '', str(hol))
        un3 = await pg.evaluate("()=>{ window.__twUS({asof:'x',items:[{k:'道瓊',v:1,d:1}]}, '2026-11-27'); var e=document.getElementById('usNote'); var a=[e.hidden,e.textContent]; window.__twUS({asof:'x',items:[{k:'道瓊',v:1,d:1}],note:'美股 11/26 感恩節休市'}, '2026-11-27'); a.push(e.textContent); return a; }")
        check(tag + '美股卡：休市日無提醒時自動補標、已有提醒時不重複', un3[0] is False and '自動判斷' in un3[1] and '自動判斷' not in un3[2], str(un3))
        un2 = await pg.evaluate("()=>{ window.__twUS({asof:'x',items:[{k:'道瓊',v:1,d:1}]}, '2026-11-25'); var a=document.getElementById('usNote').hidden; window.__twUS({asof:'x',items:[{k:'道瓊',v:1,d:1}],note:'測試<b>'}, '2026-11-25'); var e=document.getElementById('usNote'); return [a,e.hidden,e.textContent,e.innerHTML.indexOf('<b>')<0]; }")
        check(tag + '美股卡：提醒列可切換且跳脫文字', un2[0] is True and un2[1] is False and '測試<b>' in un2[2] and un2[3], str(un2))
        us4 = await pg.evaluate("()=>{ var e=document.getElementById('usNote'), I=[{k:'道瓊',v:1,d:1}]; window.__twUS({asof:'美東 12/2 收盤',items:I}, '2026-12-02', '2026-12-03'); var a=[e.hidden,e.textContent]; window.__twUS({asof:'美東 12/3 收盤',items:I}, '2026-12-02', '2026-12-03'); a.push(e.hidden); a.push(window.__twUSStale('美東 12/31 收盤','2027-01-04')); a.push(window.__twUSStale('美東 1/4 收盤','2026-12-31')); return a; }")
        check(tag + '美股卡：美股資料早於台股交易日時自動提醒（含跨年）', us4[0] is False and '早於台股交易日 12/3' in us4[1] and us4[2] is True and '12/31' in us4[3] and us4[4] == '', str(us4))
        uh = await pg.evaluate("()=>{ window.__twUS(null); var a=document.getElementById('usBox').hidden; window.__twUS({asof:'x'}); var b=document.getElementById('usBox').hidden; window.__twUS(%s); return [a,b,document.getElementById('usBox').hidden]; }" % json.dumps(US, ensure_ascii=False))
        check(tag + '美股卡：缺欄位時隱藏、恢復後顯示', uh == [True, True, False], str(uh))
    for href in ('#outlook', '#win', '#idx', '#trend', '#chips', '#ana', '#src', '#install', '#iter'):
        await pg.click(f'nav a[href="{href}"]')
        await pg.wait_for_timeout(250)
        top = await pg.eval_on_selector(href, 'e=>e.getBoundingClientRect().top')
        check(tag + f'導覽 {href} 可跳轉', -5 <= top <= 140, f'top={top:.0f}')

    # 下載按鈕
    async with pg.expect_download(timeout=5000) as dl_info:
        await pg.click('#dlBtn')
    dl = await dl_info.value
    path = os.path.join(OUT, f'downloaded_{mode}.html')
    await dl.save_as(path)
    got = open(path, encoding='utf-8').read()
    check(tag + '下載：檔名正確', dl.suggested_filename == 'tw-index.html', dl.suggested_filename)
    check(tag + '下載：內容完整', got.count('data-keep') >= 3 and 'id="snapshot"' in got and 'id="iterlog"' in got)
    check(tag + '下載：沒有夾帶已渲染的資料', '<tr>' not in got.split('id="instTbl"')[1][:30])
    # 下載的檔案本身能開、能跑
    pg2 = await ctx.new_page()
    e2 = []
    pg2.on('pageerror', lambda e: e2.append(str(e)))
    await pg2.goto('file://' + os.path.abspath(path))
    await pg2.wait_for_timeout(1200)
    check(tag + '下載的檔案可正常開啟執行', not e2 and re.search(r'\d', await pg2.inner_text('#price')), '; '.join(e2))
    await pg2.close()

    # 複製按鈕
    await pg.click('#copyBtn')
    await pg.wait_for_timeout(400)
    try:
        clip = await pg.evaluate('navigator.clipboard.readText()')
    except Exception as e:
        clip = ''
    check(tag + '複製原始碼：剪貼簿內容正確', clip.startswith('<!DOCTYPE html>') and 'id="snapshot"' in clip, f'{len(clip)} 字')

    # 迭代紀錄
    n = await pg.eval_on_selector_all('#logList .when', 'es=>es.length')
    check(tag + '迭代紀錄有顯示且有日期時間', n >= 1 and re.search(r'\d{4}-\d{2}-\d{2} \d{2}:\d{2}', await pg.inner_text('#logList .when')))
    # 迭代紀錄收合
    st = await pg.eval_on_selector_all('#logList details.entry', 'ds=>ds.map(d=>d.open)')
    check(tag + '迭代紀錄：每筆可收合，只有最新一筆預設展開', len(st) == n and st[:1] == [True] and not any(st[1:]), f'{sum(st)}/{len(st)} 展開')
    await pg.click('#logList details.entry:nth-of-type(1) > summary')
    await pg.wait_for_timeout(150)
    o1 = await pg.eval_on_selector('#logList details.entry', 'd=>d.open')
    vis = await pg.eval_on_selector('#logList details.entry', 'd=>d.offsetHeight - d.querySelector("summary").offsetHeight')
    check(tag + '迭代紀錄：點標題可收合最新一筆', o1 is False and vis <= 2, f'open={o1}, 內容高 {vis}px')
    if len(st) > 1:
        await pg.click('#logList details.entry:nth-of-type(2) > summary')
        await pg.wait_for_timeout(150)
        o2 = await pg.eval_on_selector('#logList details.entry:nth-of-type(2)', 'd=>d.open')
        check(tag + '迭代紀錄：點標題可展開較早一筆', o2 is True, f'open={o2}')
    await pg.click('#logToggle')
    await pg.wait_for_timeout(150)
    st2 = await pg.eval_on_selector_all('#logList details.entry', 'ds=>ds.map(d=>d.open)')
    lb2 = await pg.inner_text('#logToggle')
    check(tag + '迭代紀錄：「全部展開」按鈕展開全部', all(st2) and lb2 == '全部收合', f'{sum(st2)}/{len(st2)}，按鈕={lb2}')
    await pg.click('#logToggle')
    await pg.wait_for_timeout(150)
    st3 = await pg.eval_on_selector_all('#logList details.entry', 'ds=>ds.map(d=>d.open)')
    lb3 = await pg.inner_text('#logToggle')
    check(tag + '迭代紀錄：「全部收合」按鈕收合全部', not any(st3) and lb3 == '全部展開', f'{sum(st3)}/{len(st3)}，按鈕={lb3}')
    tb = await pg.eval_on_selector('#logToggle', 'e=>{var r=e.getBoundingClientRect();return [r.right, r.height]}')
    check(tag + '迭代紀錄：收合按鈕在 390px 內完整顯示', tb[0] <= 390 and tb[1] >= 24, f'right={tb[0]:.0f}')
    # 版面不溢出
    ov = await pg.evaluate('document.documentElement.scrollWidth - window.innerWidth')
    check(tag + '手機寬度不會左右溢出', ov <= 1, f'{ov}px')
    us = await pg.inner_text('#updState')
    check(tag + '自動更新：連不上 GitHub 時顯示原因、不影響頁面', '無法檢查更新' in us, us)
    check(tag + '沒有 JavaScript 錯誤', not errs, '; '.join(errs))

    await pg.evaluate('window.scrollTo(0,0)')
    await pg.screenshot(path=os.path.join(OUT, f'shot_{mode}.png'), full_page=True)
    await b.close()


async def update_scenario(p, newer):
    """下載的網頁檔自動更新：模擬 GitHub 上有更新版（newer=True）或同版（newer=False）"""
    tag = '[更新-' + ('有新版' if newer else '同版') + '] '
    remote = src
    if newer:
        remote = re.sub(r'("version":\s*")v[\d.]+', r'\1v99.0', remote, count=1).replace('<h1>台股指數</h1>', '<h1>台股指數<span id="newMark">NEW</span></h1>', 1)
    b = await p.chromium.launch(executable_path=CHROME)
    ctx = await b.new_context(viewport={'width': 390, 'height': 844})
    pg = await ctx.new_page()
    errs, hits = [], {'raw': 0}

    async def h(route):
        u = route.request.url
        if 'raw.githubusercontent.com/haor741121-ship-it/tw-index/main/index.html' in u:
            hits['raw'] += 1
            return await route.fulfill(status=200, content_type='text/plain', headers={'access-control-allow-origin': '*'}, body=remote)
        return await route.abort()

    await ctx.route('https://**/*', h)
    pg.on('pageerror', lambda e: errs.append(str(e)))
    await pg.goto('file://' + HTML)
    await pg.wait_for_timeout(2500)
    us = await pg.inner_text('#updState')
    if newer:
        mark = await pg.query_selector('#newMark')
        check(tag + '打開下載檔會自動換成 GitHub 上的新版', mark is not None and 'v99.0' in us, us)
        check(tag + '換版後不會一直重複檢查（只抓 1 次）', hits['raw'] == 1, f"{hits['raw']} 次")
        check(tag + '換版後頁面仍正常顯示指數與迭代紀錄', re.search(r'\d', await pg.inner_text('#price')) and await pg.eval_on_selector_all('#logList details.entry', 'ds=>ds.length') >= 1)
        await pg.click('#refreshBtn'); await pg.wait_for_timeout(800)
        check(tag + '換版後重新整理按鈕可用', await pg.is_enabled('#refreshBtn'))
    else:
        check(tag + '同版時不換頁並顯示「已是最新版」', '已是最新版' in us and await pg.query_selector('#newMark') is None, us)
    check(tag + '沒有 JavaScript 錯誤', not errs, '; '.join(errs))
    await b.close()


async def main():
    check('原始檔只有一個 doctype（沒有多包一層外框）', len(re.findall(r'^<!doctype', src, re.I | re.M)) == 1 and src.lstrip().lower().startswith('<!doctype html>\n<html'))
    check('原始檔結尾沒有多餘的 </body></html>', src.rstrip().endswith('</html>') and len(re.findall(r'^</body>', src, re.M)) == 1)
    async with async_playwright() as p:
        for m in ('live', 'fail', 'csp'):
            await scenario(p, m)
        await update_scenario(p, True)
        await update_scenario(p, False)
    fails = 0
    for n, ok, d in results:
        print(('PASS ' if ok else 'FAIL ') + n + (f'（{d}）' if d else ''))
        fails += (not ok)
    print(f'\n共 {len(results)} 項，失敗 {fails} 項')
    sys.exit(1 if fails else 0)

asyncio.run(main())
