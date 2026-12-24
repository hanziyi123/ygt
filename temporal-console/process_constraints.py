"""Derive a candidate mask from one uploaded document pair. No site configuration."""
from collections import defaultdict, deque
import hashlib
import re
import unicodedata

TAG = re.compile(r'(?<![A-Z0-9])(?:\d{2,}[_-]?)?[A-Z]{1,8}[-_]?S?\d{2,8}[A-Z]?(?![A-Z0-9])', re.I)
ARROW = re.compile(r'\s*(?:-{1,2}>|→|⇒|⟶|送至|送往|进入|排入|返回|流入|输往)\s*')
# Instrument display vs transmitter conventions. Do not merge controller/valve signals.
ALIASES = {'TI':'TE TT', 'PI':'PT', 'PDI':'PDT', 'FI':'FT', 'LI':'LT',
           'SI':'ST', 'AI':'AT', 'FIQ':'FT'}


def clean(value):
    return unicodedata.normalize('NFKC', str(value or '')).upper().replace('\n', '').strip()


def key(text):
    return re.sub(r'[\s_-]', '', clean(text).split('.')[0])


def tags(text):
    return [key(s) for s in TAG.findall(re.sub('I+段','段',clean(text)))]


def digest(file):
    file.seek(0)
    hasher = hashlib.sha256()
    for chunk in iter(lambda:file.read(1024*1024), b''):
        hasher.update(chunk)
    file.seek(0)
    return hasher.hexdigest()


def read_diagram(file):
    from PIL import Image
    from rapidocr_onnxruntime import RapidOCR
    import numpy as np
    file.seek(0)
    with Image.open(file, formats=('PNG', 'JPEG')) as image:
        image = image.convert('RGB')
        ocr = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        result, _ = ocr(np.asarray(image)[:, :, ::-1].copy(), use_cls=False)
    return [clean(text) for _, text, score in (result or []) if float(score) >= .72]


class Evidence:
    def __init__(self):
        self.groups = defaultdict(set)
        self.routes = defaultdict(dict)
        self.labels = {}
        self.prefixes = {}
        self.stages = defaultdict(set)
        self.points = set()
        self.diagram = set()
        self.summary = {}

    def register(self, tag, label=None):
        self.labels.setdefault(tag, label or tag)
        self.points.add(tag)

    def connect(self, a, b, ref):
        if a and b and a != b:
            self.routes[a].setdefault(b, ref)

    def arrows(self, text, ref):
        for line in re.split(r'[;；。]', text):
            parts = ARROW.split(line)
            for left, right in zip(parts, parts[1:]):
                if re.match(r'^\d+(?![\dA-Z_-])', right):
                    continue
                a, b = tags(left), tags(right)
                if a and b:
                    self.connect(a[-1], b[0], ref)
                    self.register(a[-1])
                    self.register(b[0])

    def table(self, rows, ref):
        if not rows:
            return
        headers = [clean(x).replace(' ', '') for x in rows[0]]
        def col(pattern):
            return next((i for i, h in enumerate(headers) if re.search(pattern, h)), None)
        point = col(r'^(?:点位/位号|位号|仪表位号|测点|点位|变量|标签|TAG|POINT|INSTRUMENT)')
        area = col(r'^(?:所属)?(?:区域|单元|工段|工序|工艺段|AREA|UNIT|SECTION)')
        device = col(r'^(?:关联|所属|主要)?(?:设备|装置|位置|EQUIPMENT|LOCATION)')
        control = col(r'关联位号|控制位号|回路位号')
        source = col(r'^(来源|源位号|上游|起点|FROM|SOURCE)')
        target = col(r'^(目标|下游|终点|TO$|TARGET)')
        lab = col(r'化验点位|取样点位')
        adjacent = col(r'相邻.*位号|同物流.*位号')
        stage = col(r'工艺环节|工艺步骤|PROCESS STEP|STAGE')
        for row in rows[1:]:
            cells = [clean(c) for c in row]
            def value(idx):
                return cells[idx] if idx is not None and idx < len(cells) else ''
            if any('报警栏' in s or s in ('报警','ALARM') for s in cells):
                continue
            for s in cells:
                self.arrows(s, ref)
            if value(stage) and value(device):
                for dev in tags(value(device)):
                    self.stages[dev].add(value(stage))
            if value(source) and value(target):
                a, b = key(value(source)), key(value(target))
                self.register(a)
                self.register(b)
                self.connect(a, b, ref)
            if value(control):
                members = tags(value(control))
                for m in members:
                    self.register(m)
                    self.groups[m].add('控制回路 · '+cells[0])
            label = value(point) or value(lab)
            if not label:
                continue
            codes = tags(label.split('(')[0]) or [key(label.split('(')[0])]
            if not codes[0]:
                continue
            tag = codes[0]
            self.register(tag, label)
            prefix = re.search(r'\(([^()*]+)[_-]\*\)', label)
            if prefix:
                self.prefixes[prefix[1]] = tag
            if value(area):
                self.groups[tag].add('区域 · '+value(area))
            if value(device):
                location = value(device)
                equipment = tags(location)
                if not equipment and location not in ('-', '—', '无'):
                    self.groups[tag].add('位置 · '+location)
                for dev in tags(ARROW.split(location)[0]):
                    self.groups[tag].add('设备 · '+dev)
            for m in tags(value(adjacent)):
                self.register(m)
                self.groups[tag].add('取样邻点 · '+m)
                self.groups[m].add('取样邻点 · '+m)

    def match(self, column):
        name = clean(column)
        for prefix, tag in self.prefixes.items():
            if name.startswith((prefix+'_', prefix+'-')):
                return tag, '化验前缀'
        if re.search(r'\.(SV|SP|FAIL|ALM\w*)$',name):
            return None, '设定或报警信号'
        code = key(name)
        if code in self.points:
            return code, '原位号'
        bare = re.sub(r'^\d+(?=[A-Z])', '', code)
        if bare in self.points:
            return bare, '省略装置前缀'
        alternatives = set()
        for display, variants in ALIASES.items():
            for variant in variants.split():
                if not re.fullmatch(variant+r'\d+[A-Z]?',bare):
                    continue
                candidate = display+bare[len(variant):]
                if candidate in self.points:
                    alternatives.add(candidate)
                if variant == 'AT' and candidate[-1].isalpha() and candidate[:-1] in self.points:
                    alternatives.add(candidate[:-1])
        if len(alternatives)==1:
            return alternatives.pop(), '仪表别名'
        return None, '位号有歧义' if alternatives else '资料中未匹配'

    def devices(self, tag):
        return {g.split(' · ',1)[1] for g in self.groups.get(tag,()) if g.startswith('设备 · ')}

    def path(self, a, b):
        # Edge direction comes only from explicit links. No order inferred from page layout.
        ends = {b} | self.devices(b)
        stages = {s for dev in self.devices(b) for s in self.stages.get(dev,())}
        related = {dev for dev, group in self.stages.items() if stages & group}
        todo = deque([[s] for s in [a, *sorted(self.devices(a))]])
        visited = set()
        while todo:
            chain = todo.popleft()
            tip = chain[-1]
            if tip in visited:
                continue
            visited.add(tip)
            for other in self.routes.get(tip, {}):
                if other in ends or other in related:
                    suffix = '' if other in ends else '，进入目标所在工艺环节'
                    return ' → '.join(chain+[other])+'（'+self.routes[tip][other]+suffix+'）'
                todo.append(chain+[other])
        return ''

    def explain(self, a, b):
        if a == b:
            return '相同仪表或取样点'
        if a in self.routes.get(b, {}) and b not in self.routes.get(a, {}):
            return ''
        if b in self.routes.get(a, {}):
            return a+' → '+b+'（'+self.routes[a][b]+'）'
        shared = self.groups.get(a,set()) & self.groups.get(b,set())
        if shared:
            return min(shared, key=lambda x: (x.startswith('区域'), x))
        return self.path(a, b)

    def screen(self, target, choices, overrides=None):
        overrides = {} if overrides is None else overrides
        if (not isinstance(overrides, dict) or set(overrides)-set(choices)
                or any(type(v) is not bool for v in overrides.values())):
            raise ValueError('工艺筛选调整与已选候选不一致，请重新核对。')
        goal, how = self.match(target)
        if not goal:
            raise ValueError(f'目标 {target} 未能唯一匹配工艺资料，请核对位号。')
        kept, removed, methods = {}, {}, {}
        for col in choices:
            tag, reason = self.match(col)
            why = self.explain(tag, goal) if tag else ''
            if tag:
                methods[col] = self.describe(tag, reason)
                if not why:
                    reason = '没有已识别的关联或上游路径'
            if col in overrides:
                if overrides[col]:
                    why = '人工补充'
                else:
                    why, reason = '', '人工排除'
            (kept if why else removed)[col] = why or reason
        return dict(files=self.summary, target=target, targetMatch=self.describe(goal, how),
                    kept=kept, removed=removed, matches=methods)

    def describe(self, tag, how):
        return self.labels[tag]+' · '+how+(' · DCS 已识别' if tag in self.diagram else '')


def parse(pdf, picture):
    import pdfplumber
    result = Evidence()
    pdf_hash, image_hash = digest(pdf), digest(picture)
    try:
        with pdfplumber.open(pdf) as doc:
            for n,page in enumerate(doc.pages,1):
                ref = f'PDF 第 {n} 页'
                tables = page.find_tables()
                for table in tables:
                    result.table(table.extract(),ref)
                # Avoid joining a flow arrow to the next column of a table.
                def outside(obj):
                    return not any(t.bbox[0] <= obj['x0'] <= t.bbox[2] and
                                   t.bbox[1] <= obj['top'] <= t.bbox[3] for t in tables)
                for line in page.filter(outside).extract_text().splitlines():
                    if ARROW.search(line):
                        result.arrows(line,ref)
                page.close()
    except Exception as exc:
        raise ValueError('无法读取工艺 PDF，请提供未加密且带文字的 PDF。') from exc
    if not result.points:
        raise ValueError('PDF 中没有可识别的位号表或明确流向，请使用带文字和位号的工艺资料。')
    try:
        labels = read_diagram(picture)
    except Exception as exc:
        raise ValueError('无法识别 DCS 图，请核对图片和本机 OCR 依赖。') from exc
    found = {s for label in labels for s in tags(label.replace(' ',''))}
    result.diagram = {s for s in found if s in result.points}
    if not result.diagram:
        raise ValueError('DCS 与 PDF 没有识别到共同位号，请检查图纸是否配套、清晰。')
    for line in labels:
        if ARROW.search(line) and set(tags(line)) <= result.points:
            result.arrows(line,'DCS 文字')
    result.summary = dict(pdfSha256=pdf_hash, imageSha256=image_hash, points=len(result.points),
                          common=len(result.diagram), links=sum(map(len,result.routes.values())))
    return result
