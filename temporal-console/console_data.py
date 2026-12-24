"""Data adapter for the local console. Training and graph decisions stay in discover.py."""
import csv
import io
import os
import re
import threading
import weakref
from tempfile import TemporaryFile

import pyarrow as pa
import pyarrow.parquet as pq

from settings import np, pd


class ParquetSource:
    """Retain the temporary upload, never the whole decoded table."""
    def __init__(self, stream):
        try:
            # The request closes its stream on return. Keep our own descriptor.
            self.file = os.fdopen(os.dup(stream.fileno()), "rb")
        except (AttributeError, io.UnsupportedOperation):
            self.file = TemporaryFile()
            stream.seek(0)
            self.file.write(stream.read())
        self.file.seek(0)
        self._cleanup = weakref.finalize(self, self.file.close)
        self.lock = threading.Lock()
        try:
            self.reader = pq.ParquetFile(self.file, pre_buffer=False)
            schema = self.reader.schema_arrow
            self.rows = self.reader.metadata.num_rows
            if self.rows < 2 or len(schema) < 3:
                raise ValueError("请提供时间列和至少两个测量列。")
            if len(set(schema.names)) != len(schema):
                raise ValueError("列名不能重复。")
            self.fields = {}
            self.numeric = []
            self.datecols = []
            for field in schema:
                name = field.name
                if name == "__index_level_0__" and "时间索引" not in schema.names:
                    name = "时间索引"
                self.fields[name] = field.name
                if pa.types.is_timestamp(field.type) or pa.types.is_date(field.type):
                    self.datecols.append(name)
                if (pa.types.is_integer(field.type) or pa.types.is_floating(field.type)
                        or pa.types.is_decimal(field.type)) and "|" not in name:
                    self.numeric.append(name)
            self.columns = list(self.fields)
        except Exception:
            self.file.close()
            raise

    def select(self, columns):
        if any(c not in self.fields for c in columns) or len(set(columns)) != len(columns):
            raise ValueError("请选择文件中不同的时间列和测量列。")
        with self.lock:
            table = self.reader.read(columns=[self.fields[n] for n in columns], use_threads=False)
            result = table.to_pandas(ignore_metadata=True, use_threads=False)
        result.columns = columns
        return result

    def close(self):
        self.reader.close()
        self._cleanup()


def read_table(path, stream=None):
    if stream is None:
        with path.open("rb") as file:
            return read_table(path, file)
    if path.suffix.lower() == ".parquet":
        return ParquetSource(stream)
    else:
        for enc in ("utf-8-sig", "gb18030"):
            try:
                stream.seek(0)
                f = io.TextIOWrapper(stream, encoding=enc, newline="")
                try:
                    header = next(csv.reader(f), [])
                finally:
                    f.detach()
                if len(header) != len(set(header)):
                    raise ValueError("CSV 中有重复列名，请先把每列命名为唯一名称。")
                stream.seek(0)
                data = pd.read_csv(stream, encoding=enc)
                break
            except UnicodeDecodeError:
                if enc == "gb18030":
                    raise ValueError("无法识别 CSV 编码，请另存为 UTF-8。") from None
        if not isinstance(data.index, pd.RangeIndex):
            raise ValueError("CSV 的表头和数据列数不符，请检查分隔符。")
    data.columns = data.columns.map(str)
    if not data.columns.is_unique:
        raise ValueError("列名不能重复。")
    if len(data) < 2 or data.shape[1] < 3:
        raise ValueError("请提供时间列和至少两个测量列，建图需要 400 个有效时刻。")
    return data


def dates(series):
    if pd.api.types.is_numeric_dtype(series.dtype):
        raise ValueError("请选用日期时间列，数值时间戳请先转换为日期时间。")
    try:
        idx = pd.DatetimeIndex(pd.to_datetime(series, errors="raise"))
    except (TypeError, ValueError, OverflowError):
        raise ValueError("时间列解析失败，请检查日期格式和时区。") from None
    if idx.hasnans:
        raise ValueError("时间列有空值，请补全时间戳。")
    return idx


def select_data(data, columns):
    return data.select(columns) if isinstance(data, ParquetSource) else data[columns]


def preview(data, time, columns):
    """Show the first populated measurements, keeping missing cells JSON-safe."""
    names = [time, *columns]
    frame = select_data(data, names)
    # Blank leading periods must stay in the training series. Only skip for display.
    positions = np.flatnonzero(frame[columns].notna().any(axis=1).to_numpy())
    start = int(positions[0]) if len(positions) else 0
    part = frame.iloc[start:start + 10]
    rows = [[None if pd.isna(v) else str(v) for v in row]
            for row in part.itertuples(index=False, name=None)]
    return dict(columns=names, start=start, rows=rows)


def overview(data, key, name):
    names = list(data.columns)
    parquet = isinstance(data, ParquetSource)
    numeric = data.numeric if parquet else [
        c for c in names if pd.api.types.is_numeric_dtype(data[c]) and "|" not in c]
    nonnumeric = set(names) - set(numeric)
    datecols = data.datecols if parquet else []
    ranked = sorted((c for c in names if c in nonnumeric), key=lambda n: (
        n not in datecols, not re.search(r"time|日期|时间|时刻|clock|date|^ts$|^Unnamed: 0$", n, re.I)))
    time, freq, first, last = (ranked or names)[0], "1min", "", ""
    for col in ranked[:20]:
        try:
            idx = dates(select_data(data, [col])[col]).sort_values().unique()
            if len(idx) < 2:
                continue
            delta = (idx[1:] - idx[:-1]).value_counts().index[0]
            seconds = delta.total_seconds()
            for unit, base in (("d", 86400), ("h", 3600), ("min", 60), ("s", 1), ("ms", .001)):
                if seconds >= base and (seconds / base).is_integer():
                    freq = f"{int(seconds / base)}{unit}"
                    break
            else:
                freq = str(delta)
            first, last, time = str(idx[0]), str(idx[-1]), col
            break
        except (ValueError, OverflowError):
            continue
    return dict(key=key, name=name, rows=data.rows if parquet else len(data),
                columns=names, numeric=numeric, time=time, interval=freq, first=first, last=last)


def positive(value, label):
    if not re.fullmatch(r"[1-9]\d{0,8}", str(value)):
        raise ValueError(f"{label}请填写正整数。")
    return int(value)


def name_reason(name):
    """Only use explicit identifier names and setpoint conventions, never tag substrings."""
    tag = name.strip()
    if re.fullmatch(r"(?:序号|行号|位号|索引|行索引|编号|ID|index|row[_ ]?(?:id|num|number)|"
                    r"serial[_ ]?(?:no|number)|Unnamed:\s*\d+|__index_level_\d+__)", tag, re.I):
        return "标识列"
    if re.search(r"(?:^|[._ /:-])(?:SV|SP|set[ _-]?(?:point|value))$|(?:设定值|给定值|设定点)$", tag, re.I):
        return "设定值"
    return None


def _period(data, time, until):
    if time not in data.columns:
        raise ValueError("请选择时间列。")
    idx = dates(select_data(data, [time])[time])
    positions = pd.Series(np.arange(len(idx)), index=idx).sort_index()
    if until:
        try:
            positions = positions.loc[:until]
        except (KeyError, ValueError, TypeError):
            raise ValueError("请检查建图截止时间，如 2026-04-30 或 2026-04-30 18:00:00。") from None
    index = positions.index
    if len(index) < 2:
        raise ValueError("截止时间内的数据不足，请核对时间列和截止时间。")
    if not index.is_unique:
        stamp = index[index.duplicated()][0]
        raise ValueError(f"时间戳重复（{stamp}），请先处理重复记录。")
    return index, positions.to_numpy(), len(idx)


def _blocks(data, cols, order, rows):
    sequential = len(order) == rows and np.array_equal(order, np.arange(rows))
    width = max(1, 4_000_000 // rows)
    for start in range(0, len(cols), width):
        block = select_data(data, cols[start:start+width])
        yield block if sequential else block.iloc[order]


def _measurement(series):
    if pd.api.types.is_datetime64_any_dtype(series.dtype) or pd.api.types.is_timedelta64_dtype(series.dtype):
        return None, "时间类型"
    try:
        x = series.to_numpy(dtype=float, na_value=np.nan)
    except (ValueError, TypeError, OverflowError):
        return None, "非数值"
    if np.isinf(x).any():
        return None, "含无穷值"
    if np.isnan(x).all():
        return None, "全空"
    if np.nanmin(x) == np.nanmax(x):
        return None, "恒定"
    return x, None


def _parquet_quality(data, names):
    """Use whole-file statistics only for a complete period and flat numeric columns."""
    metadata = data.reader.metadata
    if metadata.num_columns != len(data.fields):
        return {}
    groups = [metadata.row_group(i) for i in range(metadata.num_row_groups)]
    wanted = set(names).intersection(data.numeric)
    known = {}
    for i, name in enumerate(data.columns):
        if name not in wanted:
            continue
        lo, hi = np.inf, -np.inf
        for group in groups:
            stats = group.column(i).statistics
            if stats and stats.null_count == group.num_rows:
                continue
            if not stats or not stats.has_min_max:
                break
            a, b = float(stats.min), float(stats.max)
            if np.isnan(a) or np.isnan(b):
                break
            lo, hi = min(lo, a), max(hi, b)
        else:
            if lo > hi:
                known[name] = "全空"
            elif not np.isfinite(lo) or not np.isfinite(hi):
                known[name] = "含无穷值"
            else:
                known[name] = "恒定" if lo == hi else None
    return known


def preprocess(data, time, until=""):
    """Classify candidates within the selected period. Never alter the uploaded data."""
    _, order, rows = _period(data, time, str(until).strip().replace("T", " "))
    cols = [n for n in data.columns if n != time and n.strip() and "|" not in n]
    named = {n: reason for n in cols if (reason := name_reason(n))}
    quality = {}
    if isinstance(data, ParquetSource) and len(order) == rows:
        quality = _parquet_quality(data, cols)
    remaining = [c for c in cols if c not in quality]
    for block in _blocks(data, remaining, order, rows):
        for col in block:
            _, quality[col] = _measurement(block[col])
    return dict(named=named, invalid={n: reason for n, reason in quality.items() if reason})


class InvalidMeasurements(ValueError):
    def __init__(self, columns, target):
        self.columns = columns
        details = ", ".join(columns[:4]) + (" 等" if len(columns) > 4 else "")
        if target in columns:
            message = f"目标变量 {target} 不可用，请更换目标。"
        else:
            message = f"{len(columns)} 个候选不可用，包括 {details}。"
        super().__init__(message + "请检查全空、恒定、非数值或无穷大的列。")


def prepare(data, options, *, materialize=True, auto=False):
    time, cols = options.get("time"), options.get("columns", [])
    if time not in data.columns:
        raise ValueError("请选择时间列。")
    if not isinstance(cols, list) or len(set(cols)) < 2:
        raise ValueError("请至少选择两个不同的测量变量。")
    available = set(data.columns)
    if len(cols) != len(set(cols)) or any(
            c not in available or c == time or not c.strip() or "|" in c for c in cols):
        raise ValueError("测量列不能重复、为空、包含 | 或与时间列相同。")
    lag = positive(options.get("maxlag"), "最大滞后")
    interval = str(options.get("interval", "")).strip()
    try:
        step = pd.Timedelta(interval)
        if not re.search(r"[^\d\s.]", interval) or pd.isna(step) or step <= pd.Timedelta(0):
            raise ValueError
    except (ValueError, OverflowError):
        raise ValueError("采样间隔需带单位，例如 30s、2min 或 1h。") from None
    until = str(options.get("until", "")).strip().replace("T", " ")
    index, order, rows = _period(data, time, until)
    # Count uninterrupted runs on the original rows without expanding long gaps.
    offsets = index - index[0]
    off = index[offsets % step != pd.Timedelta(0)]
    if len(off):
        raise ValueError(f"{off[0]} 不在采样网格上，请检查时间列和采样间隔。")
    n = int(offsets[-1] // step) + 1
    target = options.get("target")
    rejected = {}
    if auto and options.get("includeNamed") is not True:
        rejected = {c: reason for c in cols if c != target and (reason := name_reason(c))}
    requested = [c for c in cols if c not in rejected]
    complete = np.ones(len(index), dtype=bool)
    for block in _blocks(data, requested, order, rows):
        for name in block:
            x, reason = _measurement(block[name])
            if reason:
                rejected[name] = reason
            else:
                complete &= ~np.isnan(x)
    if rejected:
        if not auto or target in rejected:
            raise InvalidMeasurements(list(rejected), target)
        cols = [c for c in requested if c not in rejected]
        if len(cols) < 2:
            if not options.get("includeNamed") and any(name_reason(c) for c in rejected):
                raise ValueError("预处理后没有可用的候选影响变量，请检查排除明细。")
            raise InvalidMeasurements(list(rejected), target)
    ticks = (offsets[complete] // step).to_numpy()
    breaks = np.flatnonzero(np.diff(ticks) != 1) + 1
    lengths = np.diff(np.r_[0, breaks, len(ticks)])
    effective = int(np.maximum(lengths - lag, 0).sum())
    if effective < 400:
        raise ValueError(f"仅有 {effective} 个有效时刻，至少需要 400 个。请检查缺口、最大滞后和截止时间。")
    info = dict(time=time, columns=cols, interval=interval, maxlag=lag, until=until,
                valid=effective, rows=n, missing=n - len(ticks),
                first=str(index[0]), last=str(index[-1]))
    if rejected:
        info["excluded"] = rejected
    if not materialize:
        return None, info
    width = max(1, 4_000_000 // rows)
    if len(requested) > width:
        return _training_frame(data, cols, order, index, step, width), info
    return block[cols].astype(float).set_axis(index, axis=0).asfreq(step), info


def _training_frame(data, cols, order, index, step, width):
    values = np.empty((len(index), len(cols)), dtype=float, order="F")
    for start in range(0, len(cols), width):
        part = cols[start:start+width]
        block = select_data(data, part)
        values[:, start:start+len(part)] = block.iloc[order].to_numpy(dtype=float, na_value=np.nan)
    frame = pd.DataFrame(values, columns=cols, index=index, copy=False)
    if len(index) == int((index[-1] - index[0]) // step) + 1:
        return frame
    return frame.asfreq(step)
