<script setup lang="ts">
import { computed, nextTick, onMounted, ref } from 'vue';
import dayjs from 'dayjs';
import { fetchOverview, fetchRecentRuns, fetchTaskStats, fetchTrend } from '@/service/api/linkhub';
import { useEcharts } from '@/hooks/common/echarts';
import type { ECOption } from '@/hooks/common/echarts';

const loading = ref(false);
const overview = ref<Api.LinkHub.Overview>();
const taskStats = ref<Api.LinkHub.TaskStat[]>([]);
const recentRuns = ref<Api.LinkHub.Run[]>([]);
const trend = ref<Api.LinkHub.TrendPoint[]>([]);

const num = (v?: number | null): number => v ?? 0;

const formatMs = (v?: number | null): string => `${(num(v) / 1000).toFixed(1)}s`;

const cards = computed(() => {
  const o = overview.value;
  const pendingDlq = num(o?.pending_dlq);

  return [
    {
      label: '落地记录总数',
      value: num(o?.records).toLocaleString(),
      desc: `写入 ${num(o?.inserted).toLocaleString()} / 更新 ${num(o?.updated).toLocaleString()}`,
      icon: 'mdi:database-check-outline',
      color: '#2563eb'
    },
    {
      label: '记录级成功率',
      value: `${o?.record_success_rate ?? 100}%`,
      desc: `处理 ${num(o?.processed).toLocaleString()} 条，失败 ${num(o?.failed_records).toLocaleString()} 条`,
      icon: 'mdi:shield-check-outline',
      color: '#16a34a'
    },
    {
      label: 'P95 运行耗时',
      value: formatMs(o?.p95_duration_ms),
      desc: `平均 ${formatMs(o?.avg_duration_ms)} / 共 ${num(o?.runs)} 次运行`,
      icon: 'mdi:timer-outline',
      color: '#d97706'
    },
    {
      label: '待重放死信',
      value: pendingDlq.toLocaleString(),
      desc: `幂等拦截 ${num(o?.deduped).toLocaleString()} 条重复推送`,
      icon: 'mdi:alert-circle-outline',
      color: pendingDlq > 0 ? '#dc2626' : '#64748b'
    }
  ];
});

const trendOption = computed<ECOption>(() => {
  // 补全近 7 天：后端只返回有运行的日期，缺的日子要显式补 0，
  // 否则 x 轴会把不相邻的日期连成一条假趋势。
  const byDate = new Map(trend.value.map(p => [p.date, p]));
  const dates: string[] = [];
  for (let i = 6; i >= 0; i -= 1) {
    dates.push(dayjs().subtract(i, 'day').format('YYYY-MM-DD'));
  }
  const source = dates.map(d => byDate.get(d));
  const inserted = source.map(p => (p ? p.inserted : 0));
  const updated = source.map(p => (p ? p.updated : 0));
  const failed = source.map(p => (p ? p.failed : 0));

  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { data: ['新增', '更新', '失败'], top: 0, itemWidth: 10, itemHeight: 10, textStyle: { fontSize: 11 } },
    grid: { left: 8, right: 8, top: 34, bottom: 0, containLabel: true },
    xAxis: {
      type: 'category',
      data: dates.map(d => d.slice(5)),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: 'rgba(144,147,153,0.35)' } },
      axisLabel: { fontSize: 10 }
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      splitLine: { lineStyle: { color: 'rgba(144,147,153,0.15)' } },
      axisLabel: { fontSize: 10 }
    },
    series: [
      {
        name: '新增',
        type: 'bar',
        stack: 'total',
        data: inserted,
        barMaxWidth: 22
      },
      { name: '更新', type: 'bar', stack: 'total', data: updated, barMaxWidth: 22 },
      {
        name: '失败',
        type: 'bar',
        stack: 'total',
        data: failed,
        barMaxWidth: 22,
        itemStyle: { borderRadius: [3, 3, 0, 0] }
      }
    ]
  };
});

// useEcharts 在 setup 阶段就把 options 快照成 chartOptions，而图表容器是数据到位后才
// 由 v-if 渲染出来的 —— 首次 init 时拿到的永远是那个空快照（有坐标轴没柱子）。
// 所以用 onRender 在实例创建时立刻把最新 option 灌进去。
const { domRef: trendDomRef, updateOptions } = useEcharts(() => trendOption.value, {
  onRender: instance => {
    instance.hideLoading();
    instance.setOption(trendOption.value, true);
  }
});

const statusTag = (status: string) => {
  const map: Record<string, any> = {
    success: 'success',
    partial: 'warning',
    failed: 'danger',
    running: 'info'
  };
  return map[status] || 'info';
};

const timeText = (v?: string | null) => (v ? dayjs(v).format('MM-DD HH:mm:ss') : '-');

async function load() {
  loading.value = true;
  try {
    const [o, ts, rr, tr] = await Promise.all([fetchOverview(), fetchTaskStats(), fetchRecentRuns(), fetchTrend(7)]);
    overview.value = o;
    // ElTable 只接受数组，任何非数组塞进去都会让表格内部抛错、把 v-loading 卡在「请求中」
    taskStats.value = Array.isArray(ts) ? ts : [];
    recentRuns.value = Array.isArray(rr) ? rr : [];
    trend.value = Array.isArray(tr) ? tr : [];
    // 数据是异步来的：useEcharts 只在有尺寸时渲染一次，不显式重设 option 图表会一直是空图
    await nextTick();
    await updateTrendChart();
  } finally {
    loading.value = false;
  }
}

async function updateTrendChart() {
  if (!trend.value.length) return;
  // 等容器真正有了尺寸再画，否则 echarts 会按 0x0 初始化
  await nextTick();
  await updateOptions(() => trendOption.value);
}

onMounted(load);
</script>

<template>
  <div>
    <ElRow :gutter="16" class="gap-y-16px">
      <ElCol v-for="item in cards" :key="item.label" :lg="6" :md="12" :sm="24">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="flex-y-center justify-between">
            <div>
              <div class="text-13px text-gray-500">{{ item.label }}</div>
              <div class="mt-8px text-26px font-600" :style="{ color: item.color }">
                {{ item.value }}
              </div>
              <div class="mt-6px text-12px text-gray-400">
                {{ item.desc }}
              </div>
            </div>
            <SvgIcon :icon="item.icon" class="text-50px opacity-70" :style="{ color: item.color }" />
          </div>
        </ElCard>
      </ElCol>
    </ElRow>

    <ElRow :gutter="16" class="mt-16px">
      <ElCol :xs="24" :lg="14" class="mb-16px">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <template #header>
            <div class="flex items-center justify-between">
              <span class="font-600">任务成功率与耗时</span>
              <ElButton text type="primary" @click="load">刷新</ElButton>
            </div>
          </template>
          <ElTable v-loading="loading" :data="taskStats" style="width: 100%">
            <ElTableColumn prop="task_code" label="同步任务" min-width="120" />
            <ElTableColumn prop="runs" label="运行次数" min-width="120" align="center" />
            <ElTableColumn label="成功率" min-width="130">
              <template #default="{ row }">
                <ElProgress :percentage="Math.round(row.success_rate)" :stroke-width="10" />
              </template>
            </ElTableColumn>
            <ElTableColumn prop="written" label="写入条数" min-width="110" align="right" />
            <ElTableColumn label="P95 耗时" min-width="100" align="right">
              <template #default="{ row }">{{ (row.p95_ms / 1000).toFixed(2) }}s</template>
            </ElTableColumn>
          </ElTable>
        </ElCard>
      </ElCol>

      <ElCol :xs="24" :lg="10" class="mb-16px">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <template #header><span class="font-600">写入趋势（近 7 天）</span></template>
          <div v-if="trend.length" ref="trendDomRef" class="h-180px w-full" />
          <div v-else class="h-180px flex-center text-13px text-gray-400">暂无数据</div>
        </ElCard>
      </ElCol>
    </ElRow>

    <ElCard shadow="never" class="h-full rd-12px border-none">
      <template #header><span class="font-600">最近运行</span></template>
      <ElTable v-loading="loading" :data="recentRuns" style="width: 100%">
        <ElTableColumn prop="taskCode" label="任务" min-width="120" />
        <ElTableColumn label="状态" min-width="90">
          <template #default="{ row }">
            <ElTag :type="statusTag(row.status)">{{ row.status }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="mode" label="模式" min-width="110" />
        <ElTableColumn label="拉取 / 写入 / 去重 / 失败" min-width="200">
          <template #default="{ row }">
            {{ row.fetched }} / {{ row.inserted + row.updated }} / {{ row.skippedDup }} / {{ row.failed }}
          </template>
        </ElTableColumn>
        <ElTableColumn label="耗时" min-width="100" align="right">
          <template #default="{ row }">
            {{ row.durationMs ? (row.durationMs / 1000).toFixed(2) + 's' : '-' }}
          </template>
        </ElTableColumn>
        <ElTableColumn label="开始时间" min-width="150">
          <template #default="{ row }">{{ timeText(row.startedAt) }}</template>
        </ElTableColumn>
      </ElTable>
    </ElCard>
  </div>
</template>
