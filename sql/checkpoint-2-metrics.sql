SELECT
    query_id, type, exception_code, is_initial_query,
    query_duration_ms AS elapsed_ms,
    read_rows, read_bytes,
    ProfileEvents['UserTimeMicroseconds'] AS user_cpu_time_us,
    ProfileEvents['SystemTimeMicroseconds'] AS system_cpu_time_us,
    user_cpu_time_us + system_cpu_time_us AS cpu_time_us,
    mapContains(ProfileEvents, 'UserTimeMicroseconds')
        OR mapContains(ProfileEvents, 'SystemTimeMicroseconds') AS has_cpu_events,
    memory_usage AS memory_usage_bytes,
    Settings AS settings
FROM system.query_log
WHERE startsWith(query_id, {run_prefix:String})
    AND is_initial_query = 1 AND type != 'QueryStart'
ORDER BY query_id;
