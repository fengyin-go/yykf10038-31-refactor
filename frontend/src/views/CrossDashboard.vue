<template>
  <section class="page cross-dashboard">
    <header class="page-head">
      <div>
        <h2>跨模块联动看板</h2>
        <p class="page-desc">展示各业务模块间的数据联动关系与健康状况</p>
      </div>
    </header>

    <div v-if="loading" class="loading">加载中…</div>
    <div v-else-if="errorMessage" class="error-text">{{ errorMessage }}</div>

    <template v-else>
      <!-- 联动统计卡片 -->
      <div class="stat-row">
        <article class="stat-card">
          <span class="stat-label">关联链路总数</span>
          <strong class="stat-value">{{ dashboard.cross_module_stats.total_cross_links }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">跨模块联动数</span>
          <strong class="stat-value">{{ dashboard.cross_module_stats.modules_with_cross_behavior }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">活跃数据流</span>
          <strong class="stat-value">{{ dashboard.cross_module_stats.active_cross_flows }}</strong>
        </article>
      </div>

      <!-- 路线-观测联动密度 -->
      <section class="cross-section">
        <h3>巡护路线 → 物种观测 联动密度</h3>
        <p class="page-desc">
          关系版本 {{ relationVersion }}：看板分组与路线明细按同一关系版本计数，跨路线移入不重复计算。
        </p>
        <table class="data-table">
          <thead>
            <tr>
              <th>路线名称</th>
              <th>片区</th>
              <th>路线状态</th>
              <th>关联观测数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in dashboard.route_obs_density" :key="item.route_name">
              <td>{{ item.route_name }}</td>
              <td>{{ item.region }}</td>
              <td>{{ item.route_status }}</td>
              <td>{{ item.linked_observations }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 联动核查 -->
      <section class="cross-section">
        <h3>路线观测联动核查</h3>
        <div class="filter-bar">
          <label class="filter-item">
            <span>路线编号</span>
            <input v-model="checkRouteId" data-testid="check-route-id" placeholder="如 1" />
          </label>
          <button class="btn primary" data-testid="open-check" type="button" @click="createCheck">
            打开核查
          </button>
        </div>
        <p v-if="checkMessage" class="page-desc" data-testid="check-message">{{ checkMessage }}</p>
        <table v-if="checks.length" class="data-table">
          <thead>
            <tr>
              <th>核查</th>
              <th>范围</th>
              <th>状态</th>
              <th>关系版本</th>
              <th>观测数</th>
              <th>分组</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in checks" :key="item.id" :data-testid="`check-row-${item.id}`">
              <td>#{{ item.id }} {{ item.title }}</td>
              <td>{{ item.scope_label }}</td>
              <td :data-status="item.status">{{ item.status }}</td>
              <td>v{{ item.relation_version }}（共 {{ item.revision_count }} 轮）</td>
              <td>{{ item.observation_count }}</td>
              <td>
                <span v-for="group in item.groups" :key="`${group.region}-${group.route_id}`" class="legend-item">
                  {{ group.region }}：{{ group.count }}
                </span>
              </td>
              <td class="row-actions">
                <button class="link" type="button" @click="checkAction(item.id, 'interrupt')">中断</button>
                <button class="link" type="button" @click="checkAction(item.id, 'resume')">继续</button>
                <button class="link" type="button" @click="checkAction(item.id, 'supplement')">补核</button>
                <button class="link" type="button" @click="checkAction(item.id, 'audit')">审核</button>
              </td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 观测-评估联动 -->
      <section class="cross-section">
        <h3>物种观测 → 栖息地评估 驱动覆盖率</h3>
        <p>
          栖息地评估总数：{{ dashboard.habitat_coverage.total_habitat_records }}，
          其中观测驱动：{{ dashboard.habitat_coverage.observation_driven }}
          ({{ dashboard.habitat_coverage.driven_ratio }})
        </p>
      </section>

      <!-- 观测-样本联动 -->
      <section class="cross-section">
        <h3>物种观测 → 样本采集 关联率</h3>
        <p>
          观测总数：{{ dashboard.observation_sample_linkage.total_observations }}，
          有样本关联：{{ dashboard.observation_sample_linkage.observations_with_samples }}
          ({{ dashboard.observation_sample_linkage.linkage_rate }})
        </p>
      </section>

      <!-- 疫病-事件触发 -->
      <section class="cross-section" v-if="dashboard.disease_incident_triggers.length">
        <h3>疫病监测 → 突发事件 触发链</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>监测物种</th>
              <th>疫病状态</th>
              <th>触发事件数</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in dashboard.disease_incident_triggers" :key="item.disease_species">
              <td>{{ item.disease_species }}</td>
              <td>{{ item.disease_status }}</td>
              <td>{{ item.triggered_incidents }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 相机产出 -->
      <section class="cross-section">
        <h3>红外相机 → 物种观测 数据产出</h3>
        <table class="data-table">
          <thead>
            <tr>
              <th>相机编号</th>
              <th>相机状态</th>
              <th>已产出观测</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="item in dashboard.camera_production" :key="item.camera_code">
              <td>{{ item.camera_code }}</td>
              <td>{{ item.camera_status }}</td>
              <td>{{ item.has_yielded_observation ? '是' : '否' }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'
import {
  loadChecks,
  loadCrossDashboard,
  loadRelationVersions,
  openCheck,
  runCheckAction,
} from '@/api/backend-service'

const dashboard = ref<Record<string, any>>({})
const loading = ref(true)
const errorMessage = ref('')
const relationVersion = ref(0)
const checks = ref<Record<string, any>[]>([])
const checkRouteId = ref('1')
const checkMessage = ref('')

async function refreshChecks() {
  try {
    const result = await loadChecks()
    checks.value = result.checks ?? []
  } catch (error) {
    checkMessage.value = error instanceof Error ? error.message : '核查读取失败'
  }
}

async function createCheck() {
  checkMessage.value = ''
  try {
    const result = await openCheck({ route_id: Number(checkRouteId.value), operator: '值班核查员' })
    if (!result.ok) throw new Error(result.message ?? '核查打开失败')
    checkMessage.value = `已打开核查 #${result.check.id}，固定关系版本 ${result.check.relation_version}`
    await refreshChecks()
  } catch (error) {
    checkMessage.value = error instanceof Error ? error.message : '核查打开失败'
  }
}

async function checkAction(checkId: number, action: 'interrupt' | 'resume' | 'supplement' | 'audit') {
  checkMessage.value = ''
  try {
    const result = await runCheckAction(checkId, action, { operator: '值班核查员' })
    checkMessage.value = result.message ?? result.detail ?? '操作完成'
    await refreshChecks()
  } catch (error) {
    checkMessage.value = error instanceof Error ? error.message : '核查操作失败'
  }
}

onMounted(async () => {
  try {
    const [result, versions] = await Promise.all([loadCrossDashboard(), loadRelationVersions()])
    if (result.ok) {
      dashboard.value = result.dashboard
    } else {
      errorMessage.value = '跨模块看板加载失败'
    }
    relationVersion.value = versions.current_version ?? 0
    await refreshChecks()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '加载失败'
  } finally {
    loading.value = false
  }
})
</script>