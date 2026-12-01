<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue';
import { ElMessage, ElMessageBox } from 'element-plus';
import dayjs from 'dayjs';
import {
  fetchCreateTask,
  fetchDeleteTask,
  fetchInterfaceOptions,
  fetchReconcileTask,
  fetchRunTask,
  fetchTasks,
  fetchToggleTask,
  fetchUpdateTask
} from '@/service/api/linkhub';

const loading = ref(false);
const rows = ref<Api.LinkHub.Task[]>([]);
const interfaces = ref<{ label: string; value: number; code: string }[]>([]);

const dialogVisible = ref(false);
const submitting = ref(false);
const editingId = ref<number | null>(null);

const emptyForm = () => ({
  code: '',
  name: '',
  interfaceId: undefined as number | undefined,
  mode: 'incremental',
  cronExpr: '*/5 * * * *',
  batchSize: 500,
  overlapSeconds: 120,
  maxPages: 5000,
  status: 'enabled',
  description: ''
});
const form = reactive<any>(emptyForm());

const running = ref<number | null>(null);

async function load() {
  loading.value = true;
  try {
    const res = await fetchTasks({ size: 100 });
    rows.value = res.list;
    interfaces.value = await fetchInterfaceOptions();
  } finally {
    loading.value = false;
  }
}

function ifaceName(id: number) {
  return interfaces.value.find(x => x.value === id)?.label || id;
}

function openCreate() {
  editingId.value = null;
  Object.assign(form, emptyForm());
  dialogVisible.value = true;
}

function openEdit(row: Api.LinkHub.Task) {
  editingId.value = row.id;
  Object.assign(form, {
    code: row.code,
    name: row.name,
    interfaceId: row.interfaceId,
    mode: row.mode,
    cronExpr: row.cronExpr || '',
    batchSize: row.batchSize,
    overlapSeconds: row.overlapSeconds,
    maxPages: row.maxPages,
    status: row.status,
    description: row.description || ''
  });
  dialogVisible.value = true;
}

async function submit() {
  submitting.value = true;
  try {
    const payload = {
      code: form.code,
      name: form.name,
      interfaceId: form.interfaceId,
      mode: form.mode,
      targetTable: 'sync_record',
      cronExpr: form.cronExpr || null,
      batchSize: form.batchSize,
      overlapSeconds: form.overlapSeconds,
      maxPages: form.maxPages,
      status: form.status,
      description: form.description
    };
    if (editingId.value) {
      await fetchUpdateTask(editingId.value, payload);
      ElMessage.success('任务已更新');
    } else {
      await fetchCreateTask(payload);
      ElMessage.success('任务已创建');
    }
    dialogVisible.value = false;
    await load();
  } catch (e: any) {
    ElMessage.error(e.message || '保存失败');
  } finally {
    submitting.value = false;
  }
}

async function run(row: Api.LinkHub.Task, full = false) {
  running.value = row.id;
  try {
    const res = await fetchRunTask(row.id, full);
    ElMessage.success(`已触发 ${res.mode} 运行，runId=${res.runId}`);
    setTimeout(load, 1200);
  } finally {
    running.value = null;
  }
}

async function toggle(row: Api.LinkHub.Task) {
  await fetchToggleTask(row.id);
  ElMessage.success('状态已切换');
  await load();
}

async function reconcile(row: Api.LinkHub.Task) {
  const res = await fetchReconcileTask(row.id);
  ElMessage.success(`对账完成：源 ${res.source_count} 条 / 目标 ${res.target_count} 条，差异 ${res.diff}`);
}

async function remove(row: Api.LinkHub.Task) {
  await ElMessageBox.confirm(`确认删除任务 ${row.name}？`, '删除确认', { type: 'warning' });
  await fetchDeleteTask(row.id);
  ElMessage.success('已删除');
  await load();
}

const timeText = (v?: string | null) => (v ? dayjs(v).format('MM-DD HH:mm:ss') : '-');

onMounted(load);
</script>

<template>
  <div>
    <ElCard shadow="never" class="h-full rd-12px border-none">
      <template #header>
        <div class="flex items-center justify-between">
          <div>
            <span class="font-600">同步任务</span>
            <span class="ml-8px text-12px text-gray-400">增量按 update_time 水位 + 主键游标，中断后按水位续跑</span>
          </div>
          <div class="flex gap-8px">
            <ElButton @click="load">刷新</ElButton>
            <ElButton type="primary" @click="openCreate">新增任务</ElButton>
          </div>
        </div>
      </template>

      <ElTable v-loading="loading" :data="rows" style="width: 100%">
        <ElTableColumn prop="code" label="任务标识" min-width="160" />
        <ElTableColumn prop="name" label="名称" min-width="150" />
        <ElTableColumn label="接口" min-width="140">
          <template #default="{ row }">{{ ifaceName(row.interfaceId) }}</template>
        </ElTableColumn>
        <ElTableColumn label="模式" min-width="110">
          <template #default="{ row }">
            <ElTag :type="row.mode === 'incremental' ? 'success' : 'warning'">{{ row.mode }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn prop="cronExpr" label="调度" min-width="130" />
        <ElTableColumn label="批量/回退" min-width="120">
          <template #default="{ row }">{{ row.batchSize }} / {{ row.overlapSeconds }}s</template>
        </ElTableColumn>
        <ElTableColumn label="上次运行" min-width="150">
          <template #default="{ row }">{{ timeText(row.lastRunAt) }}</template>
        </ElTableColumn>
        <ElTableColumn label="下次调度" min-width="150">
          <template #default="{ row }">{{ timeText(row.nextRunAt) }}</template>
        </ElTableColumn>
        <ElTableColumn label="状态" min-width="90">
          <template #default="{ row }">
            <ElTag :type="row.status === 'enabled' ? 'success' : 'info'">{{ row.status }}</ElTag>
          </template>
        </ElTableColumn>
        <ElTableColumn label="操作" min-width="270" fixed="right">
          <template #default="{ row }">
            <ElButton link type="primary" :loading="running === row.id" @click="run(row, false)">增量</ElButton>
            <ElButton link type="warning" :loading="running === row.id" @click="run(row, true)">全量</ElButton>
            <ElButton link type="primary" @click="reconcile(row)">对账</ElButton>
            <ElButton link type="primary" @click="openEdit(row)">编辑</ElButton>
            <ElButton link type="info" @click="toggle(row)">{{ row.status === 'enabled' ? '停用' : '启用' }}</ElButton>
            <ElButton link type="danger" @click="remove(row)">删除</ElButton>
          </template>
        </ElTableColumn>
      </ElTable>

      <ElDialog v-model="dialogVisible" :title="editingId ? '编辑同步任务' : '新增同步任务'" width="600px">
        <ElForm label-width="110px">
          <ElFormItem label="任务标识" required>
            <ElInput v-model="form.code" :disabled="!!editingId" placeholder="erp_customer_sync" />
          </ElFormItem>
          <ElFormItem label="名称" required>
            <ElInput v-model="form.name" placeholder="ERP 客户增量同步" />
          </ElFormItem>
          <ElFormItem label="绑定接口" required>
            <ElSelect v-model="form.interfaceId" class="w-full">
              <ElOption v-for="i in interfaces" :key="i.value" :label="i.label" :value="i.value" />
            </ElSelect>
          </ElFormItem>
          <ElFormItem label="同步模式">
            <ElRadioGroup v-model="form.mode">
              <ElRadioButton label="incremental">增量</ElRadioButton>
              <ElRadioButton label="full">全量</ElRadioButton>
            </ElRadioGroup>
          </ElFormItem>
          <ElFormItem label="cron 表达式">
            <ElInput v-model="form.cronExpr" placeholder="*/5 * * * *" />
          </ElFormItem>
          <ElFormItem label="每页条数">
            <ElInputNumber v-model="form.batchSize" :min="1" :max="500" />
          </ElFormItem>
          <ElFormItem label="水位回退(秒)">
            <ElInputNumber v-model="form.overlapSeconds" :min="0" :max="3600" />
          </ElFormItem>
          <ElFormItem label="最大页数">
            <ElInputNumber v-model="form.maxPages" :min="1" :max="100000" />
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
