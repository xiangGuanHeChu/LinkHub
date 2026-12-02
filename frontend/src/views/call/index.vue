<script setup lang="ts">
import { computed, nextTick, onMounted, reactive, ref } from 'vue';
import dayjs from 'dayjs';
import { fetchCallLatency, fetchCallStats, fetchCalls, fetchSourceOptions } from '@/service/api/linkhub';
import { useEcharts } from '@/hooks/common/echarts';
import type { ECOption } from '@/hooks/common/echarts';

const loading = ref(false);
const rows = ref<Api.LinkHub.CallLog[]>([]);
const total = ref(0);
const sources = ref<{ label: string; value: number; code: string }[]>([]);
const stats = ref<any>();
// /calls/latency 返回 { histogram, p50, p95, p99, max, samples }，直方图在 histogram 里
const latency = ref<{
  histogram: { label: string; count: number }[];
  p50: number;
  p95: number;
  p99: number;
  max: number;
  samples: number;
}>();

const query = reactive({ source_code: '', interface_code: '', success: '', keyword: '', page_no: 1, size: 20 });

const latencyBars = computed(() => (Array.isArray(latency.value?.histogram) ? latency.value!.histogram : []));

const latencyOption = computed<ECOption>(() => {
  const bars = latencyBars.value;
  return {
    tooltip: {
      trigger: 'axis',
      axisPointer: { type: 'shadow' },
      formatter: (params: any) => {
        const p = Array.isArray(params) ? params[0] : params;
        if (!p) return '';
        const samples = latency.value?.samples ?? 0;
        const pct = samples > 0 ? ((p.value / samples) * 100).toFixed(1) : '0.0';
        return `${p.name}<br/>调用 ${p.value} 次（${pct}%）`;
      }
    },
    grid: { left: 8, right: 8, top: 16, bottom: 0, containLabel: true },
    xAxis: {
      type: 'category',
      data: bars.map(b => b.label),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: 'rgba(144,147,153,0.35)' } },
      axisLabel: { fontSize: 10, interval: 0 }
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      splitLine: { lineStyle: { color: 'rgba(144,147,153,0.15)' } },
      axisLabel: { fontSize: 10 }
    },
    series: [
      {
        name: '调用量',
        type: 'bar',
        data: bars.map(b => b.count),
        barMaxWidth: 26,
        itemStyle: { borderRadius: [3, 3, 0, 0] },
        label: { show: true, position: 'top', fontSize: 10 }
      }
    ]
  };
});

// 同 home：容器由 v-if 控制，首次 init 时 options 快照是空的，需在 onRender 里重设
const { domRef: latencyDomRef, updateOptions } = useEcharts(() => latencyOption.value, {
  onRender: instance => {
    instance.hideLoading();
    instance.setOption(latencyOption.value, true);
  }
});

async function load() {
  loading.value = true;
  try {
    const params: Record<string, any> = {
      ...query,
      source_code: query.source_code || undefined,
      interface_code: query.interface_code || undefined,
      success: query.success === '' ? undefined : query.success,
      keyword: query.keyword || undefined
    };
    const [res, st, lt] = await Promise.all([
      fetchCalls(params),
      fetchCallStats({ source_code: query.source_code || undefined }),
      fetchCallLatency()
    ]);
    rows.value = Array.isArray(res?.list) ? res.list : [];
    total.value = res?.total ?? 0;
    stats.value = st;
    latency.value = lt;
    await nextTick();
    await updateOptions(() => latencyOption.value);
  } finally {
    loading.value = false;
  }
}

const timeText = (v?: string | null) => (v ? dayjs(v).format('MM-DD HH:mm:ss') : '-');

onMounted(async () => {
  sources.value = await fetchSourceOptions();
  await load();
});
</script>

<template>
  <div>
    <ElRow :gutter="16" class="gap-y-16px">
      <ElCol :xs="12" :sm="6">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="text-13px text-gray-500">外部调用总数</div>
          <div class="mt-6px text-24px font-600">{{ stats?.calls ?? 0 }}</div>
        </ElCard>
      </ElCol>
      <ElCol :xs="12" :sm="6">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="text-13px text-gray-500">调用成功率</div>
          <div class="mt-6px text-24px text-green-600 font-600">{{ stats?.success_rate ?? 100 }}%</div>
        </ElCard>
      </ElCol>
      <ElCol :xs="12" :sm="6">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="text-13px text-gray-500">P95 延迟</div>
          <div class="mt-6px text-24px text-orange-500 font-600">{{ stats?.p95_latency_ms ?? 0 }}ms</div>
        </ElCard>
      </ElCol>
      <ElCol :xs="12" :sm="6">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="text-13px text-gray-500">降级命中缓存</div>
          <div class="mt-6px text-24px font-600">{{ stats?.cache_hit ?? 0 }}</div>
        </ElCard>
      </ElCol>
    </ElRow>

    <ElCard shadow="never" class="mt-16px h-full rd-12px border-none">
      <template #header>
        <div class="flex flex-wrap items-center justify-between gap-8px">
          <div>
            <span class="font-600">接口调用日志</span>
            <span class="ml-8px text-12px text-gray-400">每个请求带 request_id，可按任务/接口检索</span>
          </div>
          <div class="flex items-center gap-8px">
            <ElSelect
              v-model="query.source_code"
              clearable
              placeholder="全部数据源"
              style="width: 150px"
              @change="load"
            >
              <ElOption v-for="s in sources" :key="s.code" :label="s.code" :value="s.code" />
            </ElSelect>
            <ElSelect v-model="query.success" clearable placeholder="全部结果" style="width: 120px" @change="load">
              <ElOption label="成功" :value="true" />
              <ElOption label="失败" :value="false" />
            </ElSelect>
            <ElInput
              v-model="query.keyword"
              placeholder="URL / request_id"
              style="width: 200px"
              clearable
              @change="load"
            />
            <ElButton @click="load">查询</ElButton>
          </div>
        </div>
      </template>

      <div v-if="latencyBars.length" class="mb-16px">
        <div class="mb-6px flex items-center justify-between text-12px text-gray-500">
          <span>调用耗时分布（近 24h，样本 {{ latency?.samples ?? 0 }} 次）</span>
          <span>P50 {{ latency?.p50 ?? 0 }}ms / P95 {{ latency?.p95 ?? 0 }}ms / P99 {{ latency?.p99 ?? 0 }}ms</span>
        </div>
        <div ref="latencyDomRef" class="h-120px w-full" />
      </div>

      <ElTable v-loading="loading" :data="rows" style="width: 100%">
        <ElTableColumn prop="requestId" label="request_id" min-width="150" show-overflow-tooltip />
        <ElTableColumn prop="runId" label="run" min-width="70" />
        <ElTableColumn prop="interfaceCode" label="接口" min-width="130" />
        <ElTableColumn label="状态" min-width="80">
          <template #default="{ row }">
            <ElTag :type="row.success ? 'success' : 'danger'">{{ row.httpStatus ?? 'ERR' }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="latencyMs" label="耗时(ms)" min-width="90" align="right" />
        <ElTableColumn prop="attempt" label="尝试" min-width="70" align="right" />
        <ElTableColumn label="缓存" min-width="70">
          <template #default="{ row }">{{ row.cacheHit ? '是' : '-' }}</template>
        </ElTableColumn>
        <ElTableColumn prop="errorMsg" label="错误" min-width="180" show-overflow-tooltip />
        <ElTableColumn prop="url" label="URL" min-width="220" show-overflow-tooltip />
        <ElTableColumn label="时间" min-width="150">
          <template #default="{ row }">{{ timeText(row.createdAt) }}</template>
        </ElTableColumn>
      </ElTable>

      <div class="mt-16px flex justify-end">
        <ElPagination
          v-model:current-page="query.page_no"
          :page-size="query.size"
          :total="total"
          layout="total, prev, pager, next"
          @current-change="load"
        />
      </div>
    </ElCard>
  </div>
</template>
