"""只解析算术语法。用有理数保留中间结果，近似值在输出时标明。"""
import math
import re
from decimal import Decimal, Inexact, Underflow, localcontext
from fractions import Fraction

from .units import convert


MAX_LENGTH = 512
MAX_TOKENS = 128
MAX_DEPTH = 24
MAX_BITS = 4096
MAX_EXPONENT = 1000
_NORMALIZE = str.maketrans('（）×÷−', '()*/-')
_TOKEN = re.compile(r'(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?|[a-zA-Z][a-zA-Z0-9]*|π|\*\*|\S')
_PRECEDENCE = {'+': 1, '-': 1, '*': 2, '/': 2, '%': 2, '^': 3, '**': 3}
_PI = Fraction('3.1415926535897932384626433832795028841971693993751')


def _bounded(value: Fraction) -> Fraction:
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > MAX_BITS:
        raise ValueError('数值超出计算范围')
    return value


def _decimal(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def _render(value: Fraction, approximate: bool) -> str:
    with localcontext() as ctx:
        # 分母只有 2 和 5 这两种质因数时可在该精度内完整输出有限小数。
        ctx.prec = 24 if approximate else MAX_BITS
        ctx.clear_flags()
        number = _decimal(value)
        if approximate:
            return f'约 {number.normalize()}'
        if not ctx.flags[Inexact]:
            return format(number, 'f')
        ctx.prec = 24
        return f'{value}（约 {_decimal(value)}）'


class _Expression:
    def __init__(self, text: str):
        if len(text) > MAX_LENGTH:
            raise ValueError(f'表达式最多 {MAX_LENGTH} 个字符')
        self.tokens = _TOKEN.findall(text.translate(_NORMALIZE))
        if len(self.tokens) > MAX_TOKENS:
            raise ValueError('表达式过于复杂')
        self.tokens.append('')
        self.index = 0
        self.approximate = False

    def parse(self, minimum: int = 1, depth: int = 0) -> Fraction:
        if depth > MAX_DEPTH:
            raise ValueError('表达式嵌套过深')
        token = self.tokens[self.index]
        self.index += 1
        if token in ('+', '-'):
            value = self.parse(3, depth + 1)
            if token == '-':
                value = -value
        elif token == '(' or (token and token[0].isalpha() and self.tokens[self.index] == '('):
            if token != '(':
                self.index += 1
            value = self.parse(1, depth + 1)
            if self.tokens[self.index] != ')':
                raise ValueError('请检查括号和函数参数')
            self.index += 1
            if token != '(':
                value = self._function(token, value)
        elif token in ('pi', 'π', 'e'):
            self.approximate = True
            value = _PI if token != 'e' else Fraction(Decimal(1).exp())
        elif token and token[0] in '0123456789.' and token != '.':
            digits, _, exponent = token.lower().partition('e')
            if len(digits) > 80 or (exponent and abs(int(exponent)) > 200):
                raise ValueError('输入数字过长或指数过大')
            value = Fraction(token)
        else:
            raise ValueError('表达式格式有误或含不支持的符号')

        # 同级加减乘除从左向右，幂从右向左，且优先于前置负号。
        while (priority := _PRECEDENCE.get(self.tokens[self.index], 0)) >= minimum:
            operator = self.tokens[self.index]
            self.index += 1
            right = self.parse(priority if priority == 3 else priority + 1, depth + 1)
            value = _bounded(self._apply(operator, value, right))
        return value

    def _function(self, name: str, value: Fraction) -> Fraction:
        if name == 'abs':
            return abs(value)
        if name in ('floor', 'ceil'):
            return Fraction(math.floor(value) if name == 'floor' else math.ceil(value))
        if name == 'sqrt':
            if value < 0:
                raise ValueError('负数不能开实数平方根')
            root = Fraction(math.isqrt(value.numerator), math.isqrt(value.denominator))
            if root * root == value:
                return root
            self.approximate = True
            return Fraction(_decimal(value).sqrt())
        if name in ('ln', 'log10'):
            if value <= 0:
                raise ValueError('对数的参数必须为正数')
            self.approximate = True
            return Fraction(_decimal(value).ln() if name == 'ln' else _decimal(value).log10())
        raise ValueError('不支持该函数')

    def _apply(self, operator: str, left: Fraction, right: Fraction) -> Fraction:
        if operator == '+':
            return left + right
        if operator == '-':
            return left - right
        if operator == '*':
            return left * right
        if operator in ('/', '%'):
            if right == 0:
                raise ValueError('除数不能为零')
            return left / right if operator == '/' else left % right
        if abs(right) > MAX_EXPONENT:
            raise ValueError(f'幂指数绝对值不能超过 {MAX_EXPONENT}')
        if left == 0 and right <= 0:
            raise ValueError('零的指数必须大于零')
        if right.denominator != 1:
            if left < 0:
                raise ValueError('负数底数仅支持整数次幂')
            if right == Fraction(1, 2):
                return self._function('sqrt', left)
            self.approximate = True
            return Fraction(_decimal(left) ** _decimal(right))
        # 先估计幂结果的最小位数，避免先构造极大的整数再截断。
        bits = max(left.numerator.bit_length(), left.denominator.bit_length())
        if (bits - 1) * abs(right.numerator) >= MAX_BITS:
            raise ValueError('幂运算结果超出计算范围')
        return left ** right.numerator


def calculate(expression: str, from_unit: str = '', to_unit: str = '') -> str:
    try:
        with localcontext() as ctx:
            ctx.prec = 50
            ctx.Emax, ctx.Emin = 1250, -1250
            ctx.traps[Underflow] = True
            parser = _Expression(expression)
            value = parser.parse()
            if parser.tokens[parser.index]:
                raise ValueError('请检查运算符和括号')
            if from_unit or to_unit:
                if max(len(from_unit), len(to_unit)) > 24:
                    raise ValueError('单位名称过长')
                from_unit, to_unit = from_unit.strip(), to_unit.strip()
                value = convert(value, from_unit, to_unit)
            result = _render(_bounded(value), parser.approximate)
            return f'{result} {to_unit}' if to_unit else result
    except ValueError as error:
        return f'计算失败，{error}。'
    except ArithmeticError:
        return '计算失败，数值超出计算范围或参数无效。'
