"""用分数表示换算比例，温度按各单位对应的零摄氏度读数平移。"""
from fractions import Fraction


_UNITS: dict[str, tuple[str, Fraction, Fraction]] = {}


def _unit(group: str, names: str, scale: str, offset: str = '0') -> None:
    for name in names.split():
        _UNITS[name] = (group, Fraction(scale), Fraction(offset))


_unit('长度', 'mm 毫米', '0.001')
_unit('长度', 'cm 厘米', '0.01')
_unit('长度', 'm 米 公尺', '1')
_unit('长度', 'km 千米 公里', '1000')
_unit('长度', 'in inch 英寸', '0.0254')
_unit('长度', 'ft 英尺', '0.3048')
_unit('长度', 'yd 码', '0.9144')
_unit('长度', 'mi 英里', '1609.344')
_unit('面积', 'cm2 cm² 平方厘米', '0.0001')
_unit('面积', 'm2 m² 平方米', '1')
_unit('面积', 'km2 km² 平方公里 平方千米', '1000000')
_unit('面积', 'ha 公顷', '10000')
_unit('面积', '亩', '2000/3')
_unit('体积', 'mL ml 毫升 cm3 cm³ 立方厘米', '0.001')
_unit('体积', 'L l 升', '1')
_unit('体积', 'm3 m³ 立方米', '1000')
_unit('质量', 'mg 毫克', '0.000001')
_unit('质量', 'g 克', '0.001')
_unit('质量', 'kg 千克 公斤', '1')
_unit('质量', '斤 市斤', '0.5')
_unit('质量', 't 吨', '1000')
_unit('质量', 'lb lbs 磅', '0.45359237')
_unit('质量', 'oz 盎司', '0.028349523125')
_unit('时间', 'ms 毫秒', '0.001')
_unit('时间', 's 秒', '1')
_unit('时间', 'min 分钟', '60')
_unit('时间', 'h 小时', '3600')
_unit('时间', 'd 天 日', '86400')
_unit('速度', 'm/s 米/秒', '1')
_unit('速度', 'km/h 公里/小时 千米/小时', '5/18')
_unit('速度', 'mph 英里/小时', '0.44704')
_unit('温度', 'C °C ℃ 摄氏度', '1')
_unit('温度', 'F °F ℉ 华氏度', '5/9', '32')
_unit('温度', 'K 开尔文', '1', '273.15')
_unit('数据', 'B 字节', '1')
for power, prefix in enumerate('KMGT', 1):
    _unit('数据', prefix + 'B', str(1000 ** power))
    _unit('数据', prefix + 'iB', str(1024 ** power))


def convert(value: Fraction, source: str, target: str) -> Fraction:
    if not source or not target:
        raise ValueError('单位换算请同时提供 from_unit 和 to_unit')
    if source not in _UNITS or target not in _UNITS:
        raise ValueError('不支持该单位，请检查单位名称和大小写')
    group, scale, offset = _UNITS[source]
    target_group, target_scale, target_offset = _UNITS[target]
    if group != target_group:
        raise ValueError('不同类别的单位不能互相换算')
    return (value - offset) * scale / target_scale + target_offset
