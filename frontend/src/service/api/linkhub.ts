// 业务接口统一走 apiRequest：解包 { status, msg, data }，失败抛错，页面拿到的就是 data
import { apiRequest as request } from '../request';

/** 数据源 */
export function fetchSources(params?: Record<string, any>) {
  return request<{ list: Api.LinkHub.Source[]; total: number }>({ url: '/sources', method: 'get', params });
}
export function fetchSourceOptions() {
  return request<{ label: string; value: number; code: string }[]>({ url: '/sources/options', method: 'get' });
}
export function fetchCreateSource(data: Api.LinkHub.SourcePayload) {
  return request({ url: '/sources', method: 'post', data });
}
export function fetchUpdateSource(id: number, data: Api.LinkHub.SourcePayload) {
  return request({ url: `/sources/${id}`, method: 'put', data });
}
export function fetchDeleteSource(id: number) {
  return request({ url: `/sources/${id}`, method: 'delete' });
}
export function fetchTestSource(id: number) {
  return request<{
    reachable: boolean;
    latencyMs: number;
    httpStatus: number | null;
    message: string;
    sample?: any;
    total?: number | null;
  }>({
    url: `/sources/${id}/test`,
    method: 'post'
  });
}
export function fetchRateLimit() {
  return request<{ sourceCode: string; qps: number; tokens: number; burst: number }[]>({
    url: '/sources/rate-limit',
    method: 'get'
  });
}

/** 接口定义 */
export function fetchInterfaces(params?: Record<string, any>) {
  return request<{ list: Api.LinkHub.InterfaceDef[]; total: number }>({ url: '/interfaces', method: 'get', params });
}
export function fetchInterfaceOptions() {
  return request<{ label: string; value: number; code: string }[]>({ url: '/interfaces/options', method: 'get' });
}
export function fetchInterfaceMeta() {
  return request<Record<string, string[]>>({ url: '/interfaces/meta', method: 'get' });
}
export function fetchInterfaceDetail(id: number) {
  return request<Api.LinkHub.InterfaceDef>({ url: `/interfaces/${id}`, method: 'get' });
}
export function fetchCreateInterface(data: any) {
  return request({ url: '/interfaces', method: 'post', data });
}
export function fetchUpdateInterface(id: number, data: any) {
  return request({ url: `/interfaces/${id}`, method: 'put', data });
}
export function fetchDeleteInterface(id: number) {
  return request({ url: `/interfaces/${id}`, method: 'delete' });
}
export function fetchInterfacePreview(id: number, params?: Record<string, any>) {
  return request<{ raw: any; mapped: any }>({ url: `/interfaces/${id}/preview`, method: 'post', data: params || {} });
}

/** 同步任务 */
export function fetchTasks(params?: Record<string, any>) {
  return request<{ list: Api.LinkHub.Task[]; total: number }>({ url: '/tasks', method: 'get', params });
}
export function fetchCreateTask(data: any) {
  return request({ url: '/tasks', method: 'post', data });
}
export function fetchUpdateTask(id: number, data: any) {
  return request({ url: `/tasks/${id}`, method: 'put', data });
}
export function fetchDeleteTask(id: number) {
  return request({ url: `/tasks/${id}`, method: 'delete' });
}
export function fetchToggleTask(id: number) {
  return request({ url: `/tasks/${id}/toggle`, method: 'post' });
}
export function fetchRunTask(id: number, full = false) {
  return request<{ runId: number; requestId: string; mode: string }>({
    url: `/tasks/${id}/run${full ? '?full=true' : ''}`,
    method: 'post'
  });
}
export function fetchReconcileTask(id: number) {
  return request<any>({ url: `/tasks/${id}/reconcile`, method: 'post' });
}

/** 运行记录 */
export function fetchRuns(params?: Record<string, any>) {
  return request<{ list: Api.LinkHub.Run[]; total: number }>({ url: '/runs', method: 'get', params });
}
export function fetchRunDetail(id: number) {
  return request<Api.LinkHub.Run>({ url: `/runs/${id}`, method: 'get' });
}
export function fetchRunFailures(id: number) {
  return request<Api.LinkHub.DeadLetter[]>({ url: `/runs/${id}/failures`, method: 'get' });
}
export function fetchRunCalls(id: number) {
  return request<Api.LinkHub.CallLog[]>({ url: `/runs/${id}/calls`, method: 'get' });
}

/** 死信 */
export function fetchDeadletters(params?: Record<string, any>) {
  return request<{ list: Api.LinkHub.DeadLetter[]; total: number }>({ url: '/deadletters', method: 'get', params });
}
export function fetchDeadletterStats() {
  return request<{
    byStatus: Record<string, number>;
    byStage: Record<string, number>;
    byType: { type: string; count: number }[];
  }>({ url: '/deadletters/stats', method: 'get' });
}
export function fetchReplay(payload: { ids?: number[]; task_code?: string; limit?: number }) {
  return request<{ replayed: number; failed: number; total: number }>({
    url: '/deadletters/replay',
    method: 'post',
    data: payload
  });
}

/** 调用日志 */
export function fetchCalls(params?: Record<string, any>) {
  return request<{ list: Api.LinkHub.CallLog[]; total: number }>({ url: '/calls', method: 'get', params });
}
export function fetchCallStats(params?: Record<string, any>) {
  return request<{
    calls: number;
    success: number;
    cache_hit: number;
    success_rate: number;
    avg_latency_ms: number;
    p95_latency_ms: number;
  }>({ url: '/calls/stats', method: 'get', params });
}
export function fetchCallLatency(params?: Record<string, any>) {
  return request<{
    histogram: { label: string; count: number }[];
    p50: number;
    p95: number;
    p99: number;
    max: number;
    samples: number;
  }>({ url: '/calls/latency', method: 'get', params });
}

/** 落地数据 */
export function fetchRecords(params?: Record<string, any>) {
  return request<{ list: Api.LinkHub.SyncRecord[]; total: number }>({ url: '/records', method: 'get', params });
}
export function fetchRecordCounts() {
  return request<{ interfaceCode: string; count: number }[]>({ url: '/records/counts', method: 'get' });
}

/** 看板 */
export function fetchOverview() {
  return request<Api.LinkHub.Overview>({ url: '/dashboard/overview', method: 'get' });
}
export function fetchTrend(days = 7) {
  return request<Api.LinkHub.TrendPoint[]>({ url: '/dashboard/trend', method: 'get', params: { days } });
}
export function fetchTaskStats() {
  return request<Api.LinkHub.TaskStat[]>({ url: '/dashboard/task-stats', method: 'get' });
}
export function fetchRecentRuns() {
  return request<Api.LinkHub.Run[]>({ url: '/dashboard/recent-runs', method: 'get' });
}
export function fetchReconcileOverview() {
  return request<any[]>({ url: '/dashboard/reconcile', method: 'get' });
}
