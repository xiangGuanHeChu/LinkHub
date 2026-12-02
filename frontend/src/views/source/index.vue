<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import {
  fetchCreateSource,
  fetchDeleteSource,
  fetchRateLimit,
  fetchSources,
  fetchTestSource,
  fetchUpdateSource
} from '@/service/api/linkhub';

const loading = ref(false);
const rows = ref<Api.LinkHub.Source[]>([]);
const limits = ref<{ sourceCode: string; qps: number; tokens: number; burst: number }[]>([]);

const dialogVisible = ref(false);
const submitting = ref(false);
const editingId = ref<number | null>(null);

const authTypes = ['none', 'api_key', 'bearer', 'basic', 'oauth2'];
const systemTypes = ['ERP', 'CRM', 'OTHER'];

const form = reactive<any>({
  code: '',
  name: '',
  systemType: 'ERP',
  baseUrl: '',
  authType: 'api_key',
  authConfigText: '{\n  "header": "X-API-Key",\n  "value": ""\n}',
  headersText: '{}',
  timeoutMs: 3000,
  rateLimitQps: 10,
  rateLimitBurst: 10,
  status: 'enabled',
  description: ''
});

async function load() {
  loading.value = true;
  try {
    // /sources 返回的是分页对象 { list, total, ... }，不是裸数组
    const res = await fetchSources({ size: 100 });
    rows.value = Array.isArray(res?.list) ? res.list : [];
    limits.value = await fetchRateLimit();
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  editingId.value = null;
  Object.assign(form, {
    code: '',
    name: '',
    systemType: 'ERP',
    baseUrl: '',
    authType: 'api_key',
    authConfigText: '{\n  "header": "X-API-Key",\n  "value": ""\n}',
    headersText: '{}',
    timeoutMs: 3000,
    rateLimitQps: 10,
    rateLimitBurst: 10,
    status: 'enabled',
    description: ''
  });
  dialogVisible.value = true;
}

function openEdit(row: Api.LinkHub.Source) {
  editingId.value = row.id;
  Object.assign(form, {
    code: row.code,
    name: row.name,
    systemType: row.systemType,
    baseUrl: row.baseUrl,
    authType: row.authType,
    authConfigText: JSON.stringify(row.authConfig || {}, null, 2),
    headersText: JSON.stringify(row.headers || {}, null, 2),
    timeoutMs: row.timeoutMs,
    rateLimitQps: row.rateLimitQps,
    rateLimitBurst: row.rateLimitBurst,
    status: row.status,
    description: row.description || ''
  });
  dialogVisible.value = true;
}

function parseJson(text: string, label: string) {
  try {
    return JSON.parse(text || '{}');
  } catch {
    throw new Error(`${label} 不是合法 JSON`);
  }
}

async function submit() {
  submitting.value = true;
  try {
    const payload = {
      code: form.code,
      name: form.name,
      systemType: form.systemType,
      baseUrl: form.baseUrl,
      authType: form.authType,
      authConfig: parseJson(form.authConfigText, '鉴权配置'),
      headers: parseJson(form.headersText, '公共请求头'),
      timeoutMs: form.timeoutMs,
      rateLimitQps: form.rateLimitQps,
      rateLimitBurst: form.rateLimitBurst,
      status: form.status,
      description: form.description
    };
    if (editingId.value) {
      await fetchUpdateSource(editingId.value, payload);
      ElMessage.success('数据源已更新');
    } else {
      await fetchCreateSource(payload);
      ElMessage.success('数据源已创建');
    }
    dialogVisible.value = false;
    await load();
  } catch (e: any) {
    ElMessage.error(e.message || '保存失败');
  } finally {
    submitting.value = false;
  }
}

async function test(row: Api.LinkHub.Source) {
  const res = await fetchTestSource(row.id);
  if (res.reachable) {
    const http = res.httpStatus ? `HTTP ${res.httpStatus}，` : '';
    ElMessage.success(`连通正常：${http}${res.latencyMs}ms`);
  } else {
    ElMessage.error(`连通失败：${res.message}`);
  }
}

async function remove(row: Api.LinkHub.Source) {
  await ElMessageBox.confirm(`确认删除数据源 ${row.name}？`, '删除确认', { type: 'warning' });
  await fetchDeleteSource(row.id);
  ElMessage.success('已删除');
  await load();
}

onMounted(load);
</script>

<template>
  <div>
    <ElCard shadow="never" class="h-full rd-12px border-none">
      <template #header>
        <div class="flex items-center justify-between">
          <div>
            <span class="font-600">数据源</span>
            <span class="ml-8px text-12px text-gray-400">鉴权方式 / 限流 / 超时都落在配置里，新增系统不改代码</span>
          </div>
          <div class="flex gap-8px">
            <ElButton @click="load">刷新</ElButton>
            <ElButton type="primary" @click="openCreate">新增数据源</ElButton>
          </div>
        </div>
      </template>

      <ElTable v-loading="loading" :data="rows" style="width: 100%">
        <ElTableColumn prop="code" label="标识" min-width="130" />
        <ElTableColumn prop="name" label="名称" min-width="140" />
        <ElTableColumn prop="systemType" label="类型" min-width="80" />
        <ElTableColumn prop="baseUrl" label="Base URL" min-width="220" show-overflow-tooltip />
        <ElTableColumn prop="authType" label="鉴权" min-width="100" />
        <ElTableColumn label="限流" min-width="110">
          <template #default="{ row }">{{ row.rateLimitQps }} QPS / {{ row.rateLimitBurst }}</template>
        </ElTableColumn>
        <ElTableColumn label="令牌余量" min-width="110">
          <template #default="{ row }">
            {{ limits.find(x => x.sourceCode === row.code)?.tokens ?? '-' }}
          </template>
        </ElTableColumn>
        <ElTableColumn label="状态" min-width="90">
          <template #default="{ row }">
            <ElTag :type="row.status === 'enabled' ? 'success' : 'info'">{{ row.status }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn label="操作" min-width="200" fixed="right">
          <template #default="{ row }">
            <ElButton link type="primary" @click="test(row)">测试</ElButton>
            <ElButton link type="primary" @click="openEdit(row)">编辑</ElButton>
            <ElButton link type="danger" @click="remove(row)">删除</ElButton>
          </template>
        </ElTableColumn>
      </ElTable>

      <ElDialog v-model="dialogVisible" :title="editingId ? '编辑数据源' : '新增数据源'" width="620px">
        <ElForm label-width="110px" label-position="right">
          <ElFormItem label="标识" required>
            <ElInput v-model="form.code" :disabled="!!editingId" placeholder="erp" />
          </ElFormItem>
          <ElFormItem label="名称" required>
            <ElInput v-model="form.name" placeholder="集团 ERP" />
          </ElFormItem>
          <ElFormItem label="系统类型">
            <ElSelect v-model="form.systemType" class="w-full">
              <ElOption v-for="t in systemTypes" :key="t" :label="t" :value="t" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="Base URL" required>
            <ElInput v-model="form.baseUrl" placeholder="http://127.0.0.1:8100" />
          </ElFormItem>
          <ElFormItem label="鉴权方式">
            <ElSelect v-model="form.authType" class="w-full">
              <ElOption v-for="t in authTypes" :key="t" :label="t" :value="t" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="鉴权配置">
            <ElInput v-model="form.authConfigText" type="textarea" :rows="4" spellcheck="false" />
          </ElFormItem>
          <ElFormItem label="公共请求头">
            <ElInput v-model="form.headersText" type="textarea" :rows="2" spellcheck="false" />
          </ElFormItem>
          <ElFormItem label="超时(ms)">
            <ElInputNumber v-model="form.timeoutMs" :min="200" :max="60000" :step="500" />
          </ElFormItem>
          <ElFormItem label="限流 QPS">
            <ElInputNumber v-model="form.rateLimitQps" :min="1" :max="1000" />
            <span class="ml-12px text-12px text-gray-400">突发</span>
            <ElInputNumber v-model="form.rateLimitBurst" :min="1" :max="1000" class="ml-8px" />
          </ElFormItem>
          <ElFormItem label="状态">
            <ElSwitch v-model="form.status" active-value="enabled" inactive-value="disabled" />
          </ElFormItem>
          <ElFormItem label="备注">
            <ElInput v-model="form.description" type="textarea" :rows="2" />
          </ElFormItem>
        </ElForm>
        <template #footer>
          <ElButton @click="dialogVisible = false">取消</ElButton>
          <ElButton type="primary" :loading="submitting" @click="submit">保存</ElButton>
        </template>
      </ElDialog>
    </ElCard>
  </div>
</template>
