-- MetricFlow's day spine, 2000-01-01 through 2035-12-31. The comment metrics' time dimension is posted_day.
select cast(range as date) as date_day
from range(date '2000-01-01', date '2035-12-31' + interval 1 day, interval 1 day)
