-- Independent date-to-allocation join for correctness and plan comparison.
SELECT d.calendar_date AS occupancy_date,
       coalesce(sum(extract(epoch FROM (
           least(a.released_at, d.calendar_date + interval '1 day') - greatest(a.allocated_at, d.calendar_date::timestamp)
       ))) FILTER (WHERE a.allocation_id IS NOT NULL), 0)::bigint AS occupied_seconds
FROM medinsight_analytics.v_days d
LEFT JOIN medinsight.bed_allocations a
    ON a.allocated_at < d.calendar_date + interval '1 day' AND a.released_at > d.calendar_date
GROUP BY d.calendar_date ORDER BY d.calendar_date;
