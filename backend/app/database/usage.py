"""账号访问控制、按北京时间汇总的用量及当前模型单价。"""
from datetime import datetime, timedelta, timezone

from app.accounts.repository import AccountStorageError


def today():
    return datetime.now(timezone(timedelta(hours=8))).date()


def _account(row):
    return dict(id=row[0], username=row[1], role=row[2], enabled=bool(row[3]),
                daily_limit=row[4], used_today=int(row[5]))


def _price(provider, model, rates):
    return dict(provider=provider, model=model, input_price=rates[0], output_price=rates[1])


class UsageStore:
    def __init__(self, connection, catalog):
        self.connection = connection
        self.catalog = catalog

    def login_allowed(self, user_id):
        try:
            with self.connection() as db, db.cursor() as cursor:
                cursor.execute('SELECT enabled FROM account_limits WHERE user_id = %s', (user_id,))
                row = cursor.fetchone()
                return row is None or bool(row[0])
        except Exception:
            raise AccountStorageError() from None

    @staticmethod
    def _accounts(cursor, day, user_id=None):
        sql = '''
            SELECT u.id, u.username, u.role, COALESCE(l.enabled, 1), l.daily_limit,
                   COALESCE(SUM(t.input_tokens + t.output_tokens), 0)
              FROM users u LEFT JOIN account_limits l ON l.user_id = u.id
              LEFT JOIN token_usage_daily t ON t.user_id = u.id AND t.usage_date = %s
        '''
        args = [day]
        if user_id is not None:
            sql += ' WHERE u.id = %s'
            args.append(user_id)
        sql += ' GROUP BY u.id, u.username, u.role, l.enabled, l.daily_limit ORDER BY u.id'
        cursor.execute(sql, args)
        return [_account(row) for row in cursor.fetchall()]

    def access(self, user_id):
        with self.connection() as db, db.cursor() as cursor:
            accounts = self._accounts(cursor, today(), user_id)
            if not accounts:
                return False, None, 0
            account = accounts[0]
            return account['enabled'], account['daily_limit'], account['used_today']

    def update_account(self, user_id, changes):
        with self.connection() as db, db.cursor() as cursor:
            cursor.execute('SELECT role FROM users WHERE id = %s FOR UPDATE', (user_id,))
            row = cursor.fetchone()
            if row is None:
                raise LookupError
            if row[0] == 'admin' and changes.get('enabled') is False:
                raise PermissionError
            cursor.execute('''
                INSERT INTO account_limits (user_id, enabled, daily_limit) VALUES (%s, %s, %s)
                ON DUPLICATE KEY UPDATE enabled = COALESCE(%s, enabled), daily_limit = IF(%s, %s, daily_limit)
            ''', (user_id, changes.get('enabled', True), changes.get('daily_limit'),
                  changes.get('enabled'), 'daily_limit' in changes, changes.get('daily_limit')))
            account = self._accounts(cursor, today(), user_id)[0]
            db.commit()
            return account

    def record(self, user_id, provider, model, inputs, outputs, estimated):
        with self.connection() as db, db.cursor() as cursor:
            cursor.execute('''
                INSERT INTO token_usage_daily
                    (user_id, usage_date, provider, model_name, input_tokens, output_tokens, requests, estimated_requests)
                VALUES (%s, %s, %s, %s, %s, %s, 1, %s)
                ON DUPLICATE KEY UPDATE input_tokens = input_tokens + %s, output_tokens = output_tokens + %s,
                    requests = requests + 1, estimated_requests = estimated_requests + %s
            ''', (user_id, today(), provider, model, inputs, outputs, estimated, inputs, outputs, estimated))
            db.commit()

    def set_price(self, provider, model, input_price, output_price):
        if not self.catalog.allows(provider, model):
            raise ValueError('请选择系统模型列表中的模型')
        with self.connection() as db, db.cursor() as cursor:
            if input_price is None:
                cursor.execute('DELETE FROM model_prices WHERE provider = %s AND model_name = %s',
                               (provider, model))
            else:
                cursor.execute('''
                    INSERT INTO model_prices (provider, model_name, input_price, output_price) VALUES (%s, %s, %s, %s)
                    ON DUPLICATE KEY UPDATE input_price = %s, output_price = %s
                ''', (provider, model, input_price, output_price, input_price, output_price))
            db.commit()
        return _price(provider, model, (input_price, output_price))

    @staticmethod
    def _prices(cursor):
        cursor.execute('SELECT provider, model_name, input_price, output_price FROM model_prices')
        return {(provider, model): (ip, op) for provider, model, ip, op in cursor.fetchall()}

    def catalog_prices(self):
        with self.connection() as db, db.cursor() as cursor:
            rates = self._prices(cursor)
        return {
            (provider, model): (float(ip), float(op))
            for (provider, model), (ip, op) in rates.items()
            if ip is not None and op is not None and self.catalog.allows(provider, model)
        }

    def overview(self):
        with self.connection() as db, db.cursor() as cursor:
            accounts = self._accounts(cursor, today())
            rates = self._prices(cursor)
        prices = [_price(provider, model, rates.get((provider, model), (None, None)))
                  for provider, entry in self.catalog.providers.items() for model in entry.models]
        return dict(accounts=accounts, prices=prices)

    def report(self, account_id, days):
        end = today()
        start = end - timedelta(days=days - 1)
        limit = None
        with self.connection() as db, db.cursor() as cursor:
            sql = '''
                SELECT usage_date, provider, model_name, SUM(input_tokens), SUM(output_tokens),
                       SUM(requests), SUM(estimated_requests)
                  FROM token_usage_daily WHERE usage_date BETWEEN %s AND %s
            '''
            args = [start, end]
            if account_id:
                accounts = self._accounts(cursor, end, account_id)
                if not accounts:
                    raise LookupError
                limit = accounts[0]['daily_limit']
                sql += ' AND user_id = %s'
                args.append(account_id)
            rates = self._prices(cursor)
            cursor.execute(sql + ' GROUP BY usage_date, provider, model_name ORDER BY usage_date DESC, provider, model_name',
                           args)
            records = cursor.fetchall()

        rows, prices = [], {}
        used_today = 0
        for day, provider, model, inputs, outputs, requests, estimated in records:
            key = (provider, model)
            prices[key] = _price(provider, model, rates.get(key, (None, None)))
            cost = None
            if key in rates:
                ip, op = rates[key]
                cost = float((ip * inputs + op * outputs) / 1_000_000)
            total = int(inputs + outputs)
            if day == end:
                used_today += total
            rows.append(dict(date=day.isoformat(), provider=provider, model=model, input_tokens=int(inputs),
                             output_tokens=int(outputs), total_tokens=total, requests=int(requests),
                             estimated_requests=int(estimated), cost=cost))
        return dict(days=days, today=end.isoformat(), account_id=account_id, daily_limit=limit, used_today=used_today,
                    rows=rows, prices=list(prices.values()))
