<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import {
  fetchCreateInterface,
  fetchDeleteInterface,
  fetchInterfacePreview,
  fetchInterfaces,
  fetchSourceOptions,
  fetchUpdateInterface
} from '@/service/api/linkhub';

const loading = ref(false);
const rows = ref<Api.LinkHub.InterfaceDef[]>([]);
const sources = ref<{ label: string; value: number; code: string }[]>([]);

const dialogVisible = ref(false);
const submitting = ref(false);
const editingId = ref<number | null>(null);

const previewVisible = ref(false);
const previewData = ref<{ raw: any; mapped: any }>();
const previewLoading = ref(false);

const emptyForm = () => ({
  code: '',
  name: '',
  sourceId: undefined as number | undefined,
  method: 'GET',
  path: '',
  requestParamsText: '{}',
  paginationText: JSON.stringify(
    { strategy: 'keyset', size_param: 'limit', page_size: 200, key_param: 'after_id', watermark_param: 'since' },
    null,
    2
  ),
  responseParserText: JSON.stringify({ data_path: 'data.list', total_path: 'data.total' }, null, 2),
  fieldMappingText: JSON.stringify(
    [
      { target: 'code', source: 'code', type: 'str', required: true },
      { target: 'name', source: 'name', transform: ['trim'] }
    ],
    null,
    2
  ),
  primaryKeyField: 'id',
  watermarkField: '',
  watermarkFormat: 'timestamp_ms',
  retryPolicyText: JSON.stringify(
    { max_retries: 2, backoff_base_ms: 200, backoff_max_ms: 3000, retry_on_status: [429, 500, 502, 503, 504] },
    null,
    2
  ),
  dedupEnabled: true,
  status: 'enabled',
  description: ''
});

const form = reactive<any>(emptyForm());

async function load() {
  loading.value = true;
  try {
    const res = await fetchInterfaces({ size: 100 });
    rows.value = res.list;
    sources.value = await fetchSourceOptions();
  } finally {
    loading.value = false;
  }
}

function sourceName(id: number) {
  return sources.value.find(x => x.value === id)?.label || id;
}

function openCreate() {
  editingId.value = null;
  Object.assign(form, emptyForm());
  dialogVisible.value = true;
}

function openEdit(row: Api.LinkHub.InterfaceDef) {
  editingId.value = row.id;
  Object.assign(form, {
    code: row.code,
    name: row.name,
    sourceId: row.sourceId,
    method: row.method,
    path: row.path,
    requestParamsText: JSON.stringify(row.requestParams || {}, null, 2),
    paginationText: JSON.stringify(row.pagination || {}, null, 2),
    responseParserText: JSON.stringify(row.responseParser || {}, null, 2),
    fieldMappingText: JSON.stringify(row.fieldMapping || [], null, 2),
    primaryKeyField: row.primaryKeyField,
    watermarkField: row.watermarkField || '',
    watermarkFormat: row.watermarkFormat,
    retryPolicyText: JSON.stringify(row.retryPolicy || {}, null, 2),
    dedupEnabled: row.dedupEnabled,
    status: row.status,
    description: row.description || ''
  });
  dialogVisible.value = true;
}

function parseJson(text: string, label: string) {
  try {
    return JSON.parse(text || (label === '字段映射' ? '[]' : '{}'));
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
      sourceId: form.sourceId,
      method: form.method,
      path: form.path,
      requestParams: parseJson(form.requestParamsText, '请求参数'),
      pagination: parseJson(form.paginationText, '分页策略'),
      responseParser: parseJson(form.responseParserText, '响应解析'),
      fieldMapping: parseJson(form.fieldMappingText, '字段映射'),
      primaryKeyField: form.primaryKeyField,
      watermarkField: form.watermarkField || null,
      watermarkFormat: form.watermarkFormat,
      retryPolicy: parseJson(form.retryPolicyText, '重试策略'),
      dedupEnabled: form.dedupEnabled,
      status: form.status,
      description: form.description
    };
    if (editingId.value) {
      await fetchUpdateInterface(editingId.value, payload);
      ElMessage.success('接口定义已更新');
    } else {
      await fetchCreateInterface(payload);
      ElMessage.success('接口定义已创建');
    }
    dialogVisible.value = false;
    await load();
  } catch (e: any) {
    ElMessage.error(e.message || '保存失败');
  } finally {
    submitting.value = false;
  }
}

async function preview(row: Api.LinkHub.InterfaceDef) {
  previewLoading.value = true;
  previewVisible.value = true;
  previewData.value = undefined;
  try {
    previewData.value = await fetchInterfacePreview(row.id);
  } finally {
    previewLoading.value = false;
  }
}

async function remove(row: Api.LinkHub.InterfaceDef) {
  await ElMessageBox.confirm(`确认删除接口定义 ${row.name}？`, '删除确认', { type: 'warning' });
  await fetchDeleteInterface(row.id);
  ElMessage.success('已删除');
  await load();
}

onMounted(load);
</script>

<template>
  <div>
    <ElCard shadow="never" class="h-full card-wrapper rd-12px border-none">
      <template #header>
        <div class="flex items-center justify-between">
          <div>
            <span class="font-600">接口定义</span>
            <span class="ml-8px text-12px text-gray-400">鉴权 + 字段映射 + 分页策略 + 重试策略，全部是配置</span>
          </div>
          <div class="flex gap-8px">
            <ElButton @click="load">刷新</ElButton>
            <ElButton type="primary" @click="openCreate">新增接口</ElButton>
          </div>
        </div>
      </template>

      <ElTable v-loading="loading" :data="rows" style="width: 100%">
        <ElTableColumn prop="code" label="接口标识" min-width="150" />
        <ElTableColumn prop="name" label="名称" min-width="150" />
        <ElTableColumn label="数据源" min-width="130">
          <template #default="{ row }">{{ sourceName(row.sourceId) }}</template>
        </ElTableColumn>
        <ElTableColumn label="请求" min-width="200">
          <template #default="{ row }">{{ row.method }} {{ row.path }}</template>
        </ElTableColumn>
        <ElTableColumn label="分页策略" min-width="110">
          <template #default="{ row }">{{ row.pagination?.strategy || '-' }}</template>
        </ElTableColumn>
        <ElTableColumn label="增量字段" min-width="120">
          <template #default="{ row }">{{ row.watermarkField || '全量' }}</template>
        </ElTableColumn>
        <ElTableColumn label="映射字段" min-width="100" align="right">
          <template #default="{ row }">{{ (row.fieldMapping || []).length }}</template>
        </ElTableColumn>
        <ElTableColumn label="操作" min-width="200" fixed="right">
          <template #default="{ row }">
            <ElButton link type="primary" @click="preview(row)">预览映射</ElButton>
            <ElButton link type="primary" @click="openEdit(row)">编辑</ElButton>
            <ElButton link type="danger" @click="remove(row)">删除</ElButton>
          </template>
        </ElTableColumn>
      </ElTable>

      <ElDialog v-model="dialogVisible" :title="editingId ? '编辑接口定义' : '新增接口定义'" width="760px" top="6vh">
        <ElForm label-width="110px">
          <ElRow :gutter="12">
            <ElCol :span="12">
              <ElFormItem label="接口标识" required>
                <ElInput v-model="form.code" :disabled="!!editingId" placeholder="erp_customer" />
              </ElFormItem>
            </ElCol>
            <ElCol :span="12">
              <ElFormItem label="名称" required>
                <ElInput v-model="form.name" placeholder="ERP 客户主数据" />
              </ElFormItem>
            </ElCol>
            <ElCol :span="12">
              <ElFormItem label="数据源" required>
                <ElSelect v-model="form.sourceId" class="w-full">
                  <ElOption v-for="s in sources" :key="s.value" :label="s.label" :value="s.value" />
                </ElSelect>
              </ElFormItem>
            </ElCol>
            <ElCol :span="12">
              <ElFormItem label="方法">
                <ElSelect v-model="form.method" class="w-full">
                  <ElOption label="GET" value="GET" />
                  <ElOption label="POST" value="POST" />
                </ElSelect>
              </ElFormItem>
            </ElCol>
            <ElCol :span="12">
              <ElFormItem label="路径" required>
                <ElInput v-model="form.path" placeholder="/api/erp/customers" />
              </ElFormItem>
            </ElCol>
          </ElRow>

          <ElFormItem label="分页策略">
            <ElInput v-model="form.paginationText" type="textarea" :rows="5" spellcheck="false" />
          </ElFormItem>
          <ElFormItem label="响应解析">
            <ElInput v-model="form.responseParserText" type="textarea" :rows="3" spellcheck="false" />
          </ElFormItem>
          <ElFormItem label="字段映射">
            <ElInput v-model="form.fieldMappingText" type="textarea" :rows="8" spellcheck="false" />
          </ElFormItem>
          <ElFormItem label="重试策略">
            <ElInput v-model="form.retryPolicyText" type="textarea" :rows="4" spellcheck="false" />
          </ElFormItem>
          <ElFormItem label="请求参数">
            <ElInput v-model="form.requestParamsText" type="textarea" :rows="2" spellcheck="false" />
          </ElFormItem>

          <ElRow :gutter="12">
            <ElCol :span="8">
              <ElFormItem label="主键字段">
                <ElInput v-model="form.primaryKeyField" />
              </ElFormItem>
            </ElCol>
            <ElCol :span="8">
              <ElFormItem label="水位字段">
                <ElInput v-model="form.watermarkField" placeholder="update_time，留空则全量" />
              </ElFormItem>
            </ElCol>
            <ElCol :span="8">
              <ElFormItem label="水位格式">
                <ElSelect v-model="form.watermarkFormat" class="w-full">
                  <ElOption label="timestamp_ms" value="timestamp_ms" />
                  <ElOption label="timestamp_s" value="timestamp_s" />
                  <ElOption label="datetime_str" value="datetime_str" />
                </ElSelect>
              </ElFormItem>
            </ElCol>
          </ElRow>
          <ElFormItem label="幂等去重">
            <ElSwitch v-model="form.dedupEnabled" />
          </ElFormItem>
        </ElForm>
        <template #footer>
          <ElButton @click="dialogVisible = false">取消</ElButton>
          <ElButton type="primary" :loading="submitting" @click="submit">保存</ElButton>
        </template>
      </ElDialog>

      <ElDialog v-model="previewVisible" title="字段映射预览（上游原始 → 标准内部结构）" width="760px" top="8vh">
        <div v-loading="previewLoading">
          <div class="mb-8px text-13px font-600">上游原始记录</div>
          <pre class="json-box">{{ JSON.stringify(previewData?.raw, null, 2) }}</pre>
          <div class="mb-8px mt-16px text-13px font-600">映射后的标准结构</div>
          <pre class="json-box">{{ JSON.stringify(previewData?.mapped, null, 2) }}</pre>
        </div>
      </ElDialog>
    </ElCard>
  </div>
</template>

<style scoped>
.json-box {
  max-height: 260px;
  overflow: auto;
  padding: 12px;
  border-radius: 8px;
  background: rgba(15, 23, 42, 0.04);
  font-size: 12px;
  line-height: 1.6;
}
</style>
