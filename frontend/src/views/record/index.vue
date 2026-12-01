<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import dayjs from 'dayjs';
import { fetchRecordCounts, fetchRecords } from '@/service/api/linkhub';

const loading = ref(false);
const rows = ref<Api.LinkHub.SyncRecord[]>([]);
const total = ref(0);
const counts = ref<{ interfaceCode: string; count: number }[]>([]);
const query = reactive({ interface_code: '', keyword: '', page_no: 1, size: 20 });

const payloadVisible = ref(false);
const payload = ref('');

async function load() {
  loading.value = true;
  try {
    const [res, cs] = await Promise.all([
      fetchRecords({
        ...query,
        interface_code: query.interface_code || undefined,
        keyword: query.keyword || undefined
      }),
      fetchRecordCounts()
    ]);
    rows.value = Array.isArray(res?.list) ? res.list : [];
    total.value = res?.total ?? 0;
    counts.value = Array.isArray(cs) ? cs : [];
  } finally {
    loading.value = false;
  }
}

function showPayload(row: Api.LinkHub.SyncRecord) {
  payload.value = JSON.stringify(row.payload, null, 2);
  payloadVisible.value = true;
}

const timeText = (v?: string | null) => (v ? dayjs(v).format('MM-DD HH:mm:ss') : '-');

onMounted(load);
</script>

<template>
  <div>
    <ElCard shadow="never" class="h-full rd-12px border-none">
      <template #header>
        <div class="flex flex-wrap items-center justify-between gap-8px">
          <div>
            <span class="font-600">同步落地数据</span>
            <span class="ml-8px text-12px text-gray-400">
              唯一索引 (interface_code, ext_id) 兜底，内容哈希相同则跳过
            </span>
          </div>
          <div class="flex items-center gap-8px">
            <ElTag v-for="c in counts" :key="c.interfaceCode" type="info">{{ c.interfaceCode }}: {{ c.count }}</ElTag>
            <ElSelect
              v-model="query.interface_code"
              clearable
              placeholder="全部接口"
              style="width: 160px"
              @change="load"
            >
              <ElOption v-for="c in counts" :key="c.interfaceCode" :label="c.interfaceCode" :value="c.interfaceCode" />
            </ElSelect>
            <ElInput
              v-model="query.keyword"
              placeholder="ext_id / biz_key"
              style="width: 180px"
              clearable
              @change="load"
            />
            <ElButton @click="load">查询</ElButton>
          </div>
        </div>
      </template>

      <ElTable v-loading="loading" :data="rows" style="width: 100%">
        <ElTableColumn prop="id" label="#" min-width="80" />
        <ElTableColumn prop="interfaceCode" label="接口" min-width="140" />
        <ElTableColumn prop="sourceCode" label="数据源" min-width="110" />
        <ElTableColumn prop="extId" label="源主键" min-width="100" />
        <ElTableColumn prop="bizKey" label="业务键" min-width="140" />
        <ElTableColumn prop="contentHash" label="内容指纹" min-width="150" show-overflow-tooltip />
        <ElTableColumn prop="watermarkValue" label="水位值" min-width="150" />
        <ElTableColumn label="同步时间" min-width="150">
          <template #default="{ row }">{{ timeText(row.syncedAt) }}</template>
        </ElTableColumn>
        <ElTableColumn label="标准结构" min-width="100" fixed="right">
          <template #default="{ row }">
            <ElButton link type="primary" @click="showPayload(row)">查看</ElButton>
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

      <ElDialog v-model="payloadVisible" title="标准化后的内部结构" width="620px">
        <pre class="json-box">{{ payload }}</pre>
      </ElDialog>
    </ElCard>
  </div>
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
