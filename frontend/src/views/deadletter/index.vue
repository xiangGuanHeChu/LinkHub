<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import dayjs from 'dayjs';
import { ElMessage, ElMessageBox } from 'element-plus';
import { fetchDeadletterStats, fetchDeadletters, fetchReplay, fetchTasks } from '@/service/api/linkhub';

const loading = ref(false);
const rows = ref<Api.LinkHub.DeadLetter[]>([]);
const total = ref(0);
const tasks = ref<Api.LinkHub.Task[]>([]);
const stats = ref<{ byStatus: Record<string, number>; byStage: Record<string, number>; byType: any[] }>();

const query = reactive({ task_code: '', status: 'pending', stage: '', page_no: 1, size: 20 });

const rawVisible = ref(false);
const rawPayload = ref('');
const replaying = ref(false);

async function load() {
  loading.value = true;
  try {
    const [res, st] = await Promise.all([
      fetchDeadletters({
        ...query,
        task_code: query.task_code || undefined,
        status: query.status || undefined,
        stage: query.stage || undefined
      }),
      fetchDeadletterStats()
    ]);
    rows.value = res.list;
    total.value = res.total;
    stats.value = st;
  } finally {
    loading.value = false;
  }
}

async function replayAll() {
  await ElMessageBox.confirm(
    '重放会按主键回源重取最新数据后重新写入，确认重放当前筛选下所有待处理记录？',
    '一键重放',
    { type: 'warning' }
  );
  replaying.value = true;
  try {
    const res = await fetchReplay({ task_code: query.task_code || undefined, limit: 500 });
    ElMessage.success(`重放完成：成功 ${res.replayed} 条，失败 ${res.failed} 条`);
    await load();
  } finally {
    replaying.value = false;
  }
}

function showRaw(row: Api.LinkHub.DeadLetter) {
  rawPayload.value = JSON.stringify(row.rawPayload, null, 2);
  rawVisible.value = true;
}

const timeText = (v?: string | null) => (v ? dayjs(v).format('MM-DD HH:mm:ss') : '-');

onMounted(async () => {
  const t = await fetchTasks({ size: 100 });
  tasks.value = t.list;
  await load();
});
</script>

<template>
  <ElSpace direction="vertical" fill :size="16">
    <ElRow :gutter="16" class="gap-y-16px">
      <ElCol :xs="12" :sm="6">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="text-13px text-gray-500">待处理</div>
          <div class="mt-6px text-24px font-600 text-red-500">{{ stats?.byStatus?.pending ?? 0 }}</div>
        </ElCard>
      </ElCol>
      <ElCol :xs="12" :sm="6">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="text-13px text-gray-500">已重放成功</div>
          <div class="mt-6px text-24px font-600 text-green-600">{{ stats?.byStatus?.success ?? 0 }}</div>
        </ElCard>
      </ElCol>
      <ElCol :xs="24" :sm="12">
        <ElCard shadow="never" class="h-full rd-12px border-none">
          <div class="text-13px text-gray-500">失败阶段分布</div>
          <div class="mt-8px flex gap-8px flex-wrap">
            <ElTag v-for="(v, k) in stats?.byStage || {}" :key="k" type="warning">{{ k }}: {{ v }}</ElTag>
            <span v-if="!Object.keys(stats?.byStage || {}).length" class="text-13px text-gray-400">暂无</span>
          </div>
        </ElCard>
      </ElCol>
    </ElRow>

    <ElCard shadow="never" class="h-full rd-12px border-none">
      <template #header>
        <div class="flex flex-wrap items-center justify-between gap-8px">
          <div>
            <span class="font-600">死信</span>
            <span class="ml-8px text-12px text-gray-400">单条失败不阻塞整批，落库后可一键重放</span>
          </div>
          <div class="flex items-center gap-8px">
            <ElSelect v-model="query.task_code" clearable placeholder="全部任务" style="width: 170px" @change="load">
              <ElOption v-for="t in tasks" :key="t.code" :label="t.code" :value="t.code" />
            </ElSelect>
            <ElSelect v-model="query.status" clearable placeholder="全部状态" style="width: 120px" @change="load">
              <ElOption label="pending" value="pending" />
              <ElOption label="success" value="success" />
            </ElSelect>
            <ElButton @click="load">刷新</ElButton>
            <ElButton type="primary" :loading="replaying" @click="replayAll">一键重放</ElButton>
          </div>
        </div>
      </template>

      <ElTable v-loading="loading" :data="rows" style="width: 100%">
        <ElTableColumn prop="id" label="#" min-width="70" />
        <ElTableColumn prop="taskCode" label="任务" min-width="150" />
        <ElTableColumn prop="extId" label="源主键" min-width="90" />
        <ElTableColumn prop="stage" label="阶段" min-width="80" />
        <ElTableColumn prop="errorType" label="错误类型" min-width="120" />
        <ElTableColumn prop="errorMsg" label="错误信息" min-width="240" show-overflow-tooltip />
        <ElTableColumn prop="retryCount" label="重放次数" min-width="90" align="right" />
        <ElTableColumn label="状态" min-width="90">
          <template #default="{ row }">
            <ElTag :type="row.status === 'success' ? 'success' : 'danger'">{{ row.status }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn label="发生时间" min-width="150">
          <template #default="{ row }">{{ timeText(row.createdAt) }}</template>
        </ElTableColumn>
        <ElTableColumn label="原始数据" min-width="100" fixed="right">
          <template #default="{ row }">
            <ElButton link type="primary" @click="showRaw(row)">查看</ElButton>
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
    </ElCard>

    <ElDialog v-model="rawVisible" title="失败时的原始 payload" width="640px">
      <pre class="json-box">{{ rawPayload }}</pre>
    </ElDialog>
  </ElSpace>
</template>

<style scoped>
.json-box {
  max-height: 420px;
  overflow: auto;
  padding: 12px;
  border-radius: 8px;
  background: rgba(15, 23, 42, 0.04);
  font-size: 12px;
  line-height: 1.6;
}
</style>
