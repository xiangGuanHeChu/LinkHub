declare namespace Api {
  namespace LinkHub {
    interface Source {
      id: number;
      code: string;
      name: string;
      systemType: string;
      baseUrl: string;
      authType: string;
      authConfig?: Record<string, any>;
      headers?: Record<string, any>;
      timeoutMs: number;
      rateLimitQps: number;
      rateLimitBurst: number;
      status: string;
      description?: string;
      interfaceCount?: number;
      createdAt?: string;
    }

    interface InterfaceDef {
      id: number;
      sourceId: number;
      sourceCode?: string;
      code: string;
      name: string;
      method: string;
      path: string;
      requestParams?: Record<string, any>;
      pagination?: Record<string, any>;
      responseParser?: Record<string, any>;
      fieldMapping?: Record<string, any>[];
      primaryKeyField: string;
      watermarkField?: string | null;
      watermarkFormat: string;
      retryPolicy?: Record<string, any>;
      dedupEnabled: boolean;
      status: string;
      description?: string;
      taskCount?: number;
    }

    interface Task {
      id: number;
      code: string;
      name: string;
      interfaceId: number;
      interfaceCode?: string;
      mode: string;
      targetTable: string;
      cronExpr?: string | null;
      batchSize: number;
      overlapSeconds: number;
      maxPages: number;
      status: string;
      lastRunAt?: string | null;
      nextRunAt?: string | null;
      description?: string;
      lastRunStatus?: string | null;
    }

    interface Run {
      id: number;
      taskId: number;
      taskCode: string;
      runNo: number;
      triggerType: string;
      requestId: string;
      status: string;
      mode: string;
      watermarkFrom?: string | null;
      watermarkTo?: string | null;
      cursor?: string | null;
      resumeCount: number;
      pages: number;
      fetched: number;
      inserted: number;
      updated: number;
      skippedDup: number;
      failed: number;
      totalExpected?: number | null;
      startedAt?: string;
      finishedAt?: string | null;
      durationMs?: number | null;
      errorMsg?: string | null;
    }

    interface DeadLetter {
      id: number;
      runId?: number | null;
      taskCode: string;
      interfaceCode: string;
      extId?: string | null;
      bizKey?: string | null;
      stage: string;
      errorType: string;
      errorMsg: string;
      rawPayload?: any;
      retryCount: number;
      status: string;
      lastReplayAt?: string | null;
      createdAt?: string;
    }

    interface CallLog {
      id: number;
      requestId: string;
      runId?: number | null;
      sourceCode: string;
      interfaceCode: string;
      method: string;
      url: string;
      httpStatus?: number | null;
      latencyMs: number;
      attempt: number;
      items: number;
      responseBytes: number;
      success: boolean;
      cacheHit: boolean;
      errorMsg?: string | null;
      params?: Record<string, any>;
      createdAt?: string;
    }

    // 注意：不能命名为 Record，否则会在本命名空间内遮蔽 TS 内置的 Record<K, V>
    interface SyncRecord {
      id: number;
      interfaceCode: string;
      sourceCode: string;
      extId: string;
      bizKey?: string | null;
      payload: any;
      contentHash?: string;
      watermarkValue?: string | null;
      syncedAt?: string;
      createdAt?: string;
    }

    interface SourcePayload {
      code: string;
      name: string;
      systemType: string;
      baseUrl: string;
      authType: string;
      authConfig?: Record<string, any>;
      headers?: Record<string, any>;
      timeoutMs?: number;
      rateLimitQps?: number;
      rateLimitBurst?: number;
      status?: string;
      description?: string;
    }

    interface Overview {
      sources: number;
      interfaces: number;
      tasks: number;
      enabled_tasks: number;
      records: number;
      runs: number;
      run_success: number;
      run_partial: number;
      run_failed: number;
      run_success_rate: number;
      record_success_rate: number;
      processed: number;
      inserted: number;
      updated: number;
      deduped: number;
      failed_records: number;
      pending_dlq: number;
      p95_duration_ms: number;
      avg_duration_ms: number;
    }

    interface TrendPoint {
      date: string;
      inserted: number;
      updated: number;
      failed: number;
      runs: number;
    }

    interface TaskStat {
      task_code: string;
      runs: number;
      success_rate: number;
      written: number;
      avg_ms: number;
      p95_ms: number;
    }
  }
}
