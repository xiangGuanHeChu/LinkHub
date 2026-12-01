<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import dayjs from 'dayjs';
import { fetchRunCalls, fetchRunFailures, fetchRuns, fetchTasks } from '@/service/api/linkhub';

const loading = ref(false);
const rows = ref<Api.LinkHub.Run[]>([]);
const total = ref(0);
const tasks = ref<Api.LinkHub.Task[]>([]);

const query = reactive({ task_code: '', status: '', page_no: 1, size: 20 });

const drawerVisible = ref(false);
const detail = ref<Api.LinkHub.Run>();
const failures = ref<Api.LinkHub.DeadLetter[]>([]);
const calls = ref<Api.LinkHub.CallLog[]>([]);
const drawerLoading = ref(false);
const tab = ref('overview');

async function load() {
  loading.value = true;
  try {
    const res = await fetchRuns({
      ...query,
      task_code: query.task_code || undefined,
      status: query.status || undefined
    });
    rows.value = res.list;
    total.value = res.total;
  } finally {
    loading.value = false;
  }
}

async function openDetail(row: Api.LinkHub.Run) {
  drawerVisible.value = true;
  detail.value = row;
  tab.value = 'overview';
  drawerLoading.value = true;
  failures.value = [];
  calls.value = [];
  try {
    const [f, c] = await Promise.all([fetchRunFailures(row.id), fetchRunCalls(row.id)]);
    failures.value = f;
    calls.value = c;
  } finally {
    drawerLoading.value = false;
  }
}

type TagType = 'primary' | 'success' | 'warning' | 'info' | 'danger';

const statusTag = (s: string): TagType => {
  const map: Record<string, TagType> = { success: 'success', partial: 'warning', failed: 'danger', running: 'info' };

  return map[s] || 'info';
};
const timeText = (v?: string | null) => (v ? dayjs(v).format('MM-DD HH:mm:ss') : '-');
const ms = (v?: number | null) => (v == null ? '-' : `${(v / 1000).toFixed(2)}s`);

onMounted(async () => {
  const t = await fetchTasks({ size: 100 });
  tasks.value = t.list;
  await load();
});
</script>

<template>
  <div>
    <ElCard shadow="never" class="h-full rd-12px border-none">
      <template #header>
        <div class="flex flex-wrap items-center justify-between gap-8px">
          <div>
            <span class="font-600">运行记录</span>
            <span class="ml-8px text-12px text-gray-400">每次同步的水位、游标、拉取量与失败数都留痕</span>
          </div>
          <div class="flex items-center gap-8px">
            <ElSelect v-model="query.task_code" clearable placeholder="全部任务" style="width: 180px" @change="load">
              <ElOption v-for="t in tasks" :key="t.code" :label="t.code" :value="t.code" />
            </ElSelect>
            <ElSelect v-model="query.status" clearable placeholder="全部状态" style="width: 130px" @change="load">
              <ElOption label="success" value="success" />
              <ElOption label="partial" value="partial" />
              <ElOption label="failed" value="failed" />
            </ElSelect>
            <ElButton @click="load">刷新</ElButton>
          </div>
        </div>
      </template>

      <ElTable v-loading="loading" :data="rows" style="width: 100%">
        <ElTableColumn prop="id" label="#" min-width="70" />
        <ElTableColumn prop="taskCode" label="任务" min-width="150" />
        <ElTableColumn label="状态" min-width="90">
          <template #default="{ row }">
            <ElTag :type="statusTag(row.status)">{{ row.status }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn label="触发" min-width="100">
          <template #default="{ row }">
            {{ row.triggerType }}{{ row.resumeCount ? ` (续跑${row.resumeCount})` : '' }}
          </template>
        </ElTableColumn>
        <ElTableColumn prop="mode" label="模式" min-width="110" />
        <ElTableColumn label="页/拉取" min-width="110" align="right">
          <template #default="{ row }">{{ row.pages }} / {{ row.fetched }}</template>
        </ElTableColumn>
        <ElTableColumn label="写/去重/失败" min-width="140" align="right">
          <template #default="{ row }">
            <span class="text-green-600">{{ row.inserted + row.updated }}</span>
            / {{ row.skippedDup }} /
            <span :class="row.failed ? 'text-red-500' : ''">{{ row.failed }}</span>
          </template>
        </ElTableColumn>
        <ElTableColumn label="耗时" min-width="100" align="right">
          <template #default="{ row }">{{ ms(row.durationMs) }}</template>
        </ElTableColumn>
        <ElTableColumn label="开始" min-width="150">
          <template #default="{ row }">{{ timeText(row.startedAt) }}</template>
        </ElTableColumn>
        <ElTableColumn label="操作" min-width="90" fixed="right">
          <template #default="{ row }">
            <ElButton link type="primary" @click="openDetail(row)">详情</ElButton>
          </template>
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

      <ElDrawer v-model="drawerVisible" title="运行详情" size="620px">
        <div v-loading="drawerLoading">
          <ElDescriptions :column="2" border size="small">
            <ElDescriptionsItem label="运行 ID">{{ detail?.id }}</ElDescriptionsItem>
            <ElDescriptionsItem label="任务">{{ detail?.taskCode }}</ElDescriptionsItem>
            <ElDescriptionsItem label="request_id">{{ detail?.requestId }}</ElDescriptionsItem>
            <ElDescriptionsItem label="模式">{{ detail?.mode }} / {{ detail?.triggerType }}</ElDescriptionsItem>
            <ElDescriptionsItem label="水位 from">{{ detail?.watermarkFrom || '-' }}</ElDescriptionsItem>
            <ElDescriptionsItem label="水位 to">{{ detail?.watermarkTo || '-' }}</ElDescriptionsItem>
            <ElDescriptionsItem label="游标">{{ detail?.cursor || '-' }}</ElDescriptionsItem>
            <ElDescriptionsItem label="页数">{{ detail?.pages }}</ElDescriptionsItem>
            <ElDescriptionsItem label="拉取">{{ detail?.fetched }}</ElDescriptionsItem>
            <ElDescriptionsItem label="写入">{{ (detail?.inserted || 0) + (detail?.updated || 0) }}</ElDescriptionsItem>
            <ElDescriptionsItem label="去重跳过">{{ detail?.skippedDup }}</ElDescriptionsItem>
            <ElDescriptionsItem label="失败">{{ detail?.failed }}</ElDescriptionsItem>
            <ElDescriptionsItem label="耗时">{{ ms(detail?.durationMs) }}</ElDescriptionsItem>
            <ElDescriptionsItem label="错误">{{ detail?.errorMsg || '-' }}</ElDescriptionsItem>
          </ElDescriptions>

          <ElTabs v-model="tab" class="mt-16px">
            <ElTabPane :label="`失败明细 (${failures.length})`" name="failures">
              <ElTable :data="failures" style="width: 100%">
                <ElTableColumn prop="extId" label="源主键" min-width="90" />
                <ElTableColumn prop="stage" label="阶段" min-width="80" />
                <ElTableColumn prop="errorType" label="类型" min-width="110" />
                <ElTableColumn prop="errorMsg" label="原因" min-width="200" show-overflow-tooltip />
              </ElTable>
            </ElTabPane>
            <ElTabPane :label="`接口调用 (${calls.length})`" name="calls">
              <ElTable :data="calls" style="width: 100%">
                <ElTableColumn prop="httpStatus" label="状态" min-width="70" />
                <ElTableColumn prop="latencyMs" label="耗时(ms)" min-width="90" align="right" />
                <ElTableColumn prop="attempt" label="重试" min-width="70" align="right" />
                <ElTableColumn label="缓存" min-width="70">
                  <template #default="{ row }">{{ row.cacheHit ? '是' : '否' }}</template>
                </ElTableColumn>
                <ElTableColumn prop="url" label="URL" min-width="240" show-overflow-tooltip />
              </ElTable>
            </ElTabPane>
          </ElTabs>
        </div>
      </ElDrawer>
    </ElCard>
  </div>
</template>
