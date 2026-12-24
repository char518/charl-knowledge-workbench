<script setup>
import { onMounted, ref } from 'vue'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import { api } from '../../lib/api.js'
import { DEFAULT_BRAND, applyBranding, applyBrandTheme } from '../../lib/brand.js'
import { toast } from '../../store.js'

const PRESETS = [
  { name: 'Quiet Indigo', hex: '#4f5ae8' },
  { name: 'Ocean Slate', hex: '#2563eb' },
  { name: 'Deep Teal', hex: '#0d9488' },
  { name: 'Royal Violet', hex: '#7c3aed' },
  { name: 'Emerald', hex: '#059669' },
  { name: 'Graphite', hex: '#334155' }
]

const form = ref({
  mark: DEFAULT_BRAND.mark,
  name: DEFAULT_BRAND.name,
  adminName: DEFAULT_BRAND.adminName,
  adminSub: DEFAULT_BRAND.adminSub,
  portalName: DEFAULT_BRAND.portalName,
  portalSub: DEFAULT_BRAND.portalSub,
  primaryColor: DEFAULT_BRAND.primaryColor
})
const saving = ref(false)
const loading = ref(true)

onMounted(async () => {
  loading.value = true
  try {
    const res = await api.branding()
    if (res?.branding) form.value = { ...form.value, ...res.branding }
  } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
})

function pickColor(hex) {
  form.value.primaryColor = hex
  applyBrandTheme(hex)
}
function resetDefaults() {
  form.value = {
    mark: DEFAULT_BRAND.mark,
    name: DEFAULT_BRAND.name,
    adminName: DEFAULT_BRAND.adminName,
    adminSub: DEFAULT_BRAND.adminSub,
    portalName: DEFAULT_BRAND.portalName,
    portalSub: DEFAULT_BRAND.portalSub,
    primaryColor: DEFAULT_BRAND.primaryColor
  }
  applyBrandTheme(DEFAULT_BRAND.primaryColor)
}
async function save() {
  if (!/^#[0-9a-fA-F]{6}$/.test(form.value.primaryColor)) {
    return toast('主题色格式应为 #RRGGBB', 'error')
  }
  saving.value = true
  try {
    const res = await api.saveBranding(form.value)
    applyBranding(res.branding)
    form.value = { ...form.value, ...res.branding }
    toast('品牌配置已保存并立即生效', 'success')
  } catch (e) { toast(e.message, 'error') }
  finally { saving.value = false }
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="WHITE-LABEL" title="品牌与外观">
      <template #desc><p>自定义租户产品名称、徽标文字与主题主色，保存后登录页、员工门户与管理后台实时生效。</p></template>
      <template #actions>
        <button class="btn" @click="resetDefaults">恢复默认</button>
        <button class="btn primary" :disabled="saving || loading" @click="save"><span v-if="saving" class="spin" />保存并应用</button>
      </template>
    </PageHeader>

    <div class="brand-grid">
      <section class="card section-card">
        <div class="kb-form-section" style="padding-top:0;margin-top:0;border-top:0">
          <div class="kb-form-section-title">品牌文案</div>
          <div class="form-row">
            <div class="field"><label>产品名称</label><input v-model="form.name" class="input" maxlength="32" /></div>
            <div class="field"><label>Logo 简称（≤4 字）</label><input v-model="form.mark" class="input" maxlength="4" /></div>
          </div>
          <div class="form-row">
            <div class="field"><label>员工门户名称</label><input v-model="form.portalName" class="input" maxlength="32" /></div>
            <div class="field"><label>门户副标题</label><input v-model="form.portalSub" class="input" maxlength="60" /></div>
          </div>
          <div class="form-row">
            <div class="field"><label>管理后台名称</label><input v-model="form.adminName" class="input" maxlength="32" /></div>
            <div class="field"><label>后台副标题</label><input v-model="form.adminSub" class="input" maxlength="60" /></div>
          </div>
        </div>

        <div class="kb-form-section">
          <div class="kb-form-section-title">主题主色</div>
          <div class="swatch-row">
            <button v-for="p in PRESETS" :key="p.hex" type="button" class="swatch-btn"
                    :class="{ active: form.primaryColor.toLowerCase() === p.hex }"
                    @click="pickColor(p.hex)">
              <span class="swatch-dot" :style="{ background: p.hex }" />
              <span>{{ p.name }}</span>
            </button>
          </div>
          <div class="form-row" style="margin-top:12px;align-items:end">
            <div class="field" style="margin-bottom:0">
              <label>自定义十六进制色值</label>
              <div style="display:flex;gap:8px;align-items:center">
                <input type="color" :value="form.primaryColor" class="color-picker" @input="pickColor($event.target.value)" />
                <input v-model="form.primaryColor" class="input mono" maxlength="7" @input="applyBrandTheme($event.target.value)" />
              </div>
            </div>
            <div class="form-hint">系统会自动派生悬停色、浅底色、边框色与焦点环，保持整体对比度和谐。</div>
          </div>
        </div>
      </section>

      <section class="card section-card">
        <div class="kb-form-section-title">实时预览</div>
        <div class="preview-box">
          <div class="preview-bar">
            <div class="brand-logo" style="width:36px;height:36px;border-radius:10px;font-size:13px">{{ form.mark || 'KB' }}</div>
            <div>
              <div style="font-size:14px;font-weight:700">{{ form.portalName || form.name }}</div>
              <div style="font-size:10.5px;color:var(--muted)">{{ form.portalSub }}</div>
            </div>
          </div>
          <div class="preview-chat">
            <div class="preview-bubble-user">差旅住宿标准是多少？</div>
            <div class="preview-bubble-bot">
              一线城市普通员工标准为每晚 550 元<span class="preview-cite">1</span>，详情可点击引用查看来源。
            </div>
          </div>
          <div style="display:flex;gap:8px;align-items:center;margin-top:14px">
            <button type="button" class="btn primary sm">主操作按钮</button>
            <button type="button" class="btn soft sm">次级高亮</button>
            <span class="badge blue">主题徽章</span>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.brand-grid { display: grid; grid-template-columns: 1.2fr .8fr; gap: 20px; align-items: start; }
@media (max-width: 1024px) { .brand-grid { grid-template-columns: 1fr; } }
.swatch-row { display: flex; flex-wrap: wrap; gap: 8px; }
.swatch-btn {
  display: inline-flex; align-items: center; gap: 7px;
  padding: 6px 11px; border-radius: 999px; border: 1px solid var(--line);
  background: #fff; font-size: 12px; color: var(--ink-2); transition: all .14s var(--ease);
}
.swatch-btn:hover { border-color: #d0d5dd; }
.swatch-btn.active { border-color: var(--blue); background: var(--blue-soft); color: var(--blue-ink); font-weight: 600; }
.swatch-dot { width: 13px; height: 13px; border-radius: 50%; flex: none; }
.color-picker { width: 40px; height: 36px; border: 1px solid var(--line); border-radius: 8px; padding: 2px; background: #fff; cursor: pointer; flex: none; }
.preview-box { border: 1px solid var(--line); border-radius: 12px; background: var(--bg-2); padding: 16px; }
.preview-bar { display: flex; align-items: center; gap: 10px; padding-bottom: 12px; border-bottom: 1px solid var(--line-2); }
.preview-chat { display: flex; flex-direction: column; gap: 10px; margin-top: 14px; }
.preview-bubble-user { align-self: flex-end; background: var(--blue); color: #fff; padding: 8px 13px; border-radius: 12px 12px 3px 12px; font-size: 12px; }
.preview-bubble-bot { align-self: flex-start; background: #fff; border: 1px solid var(--line); padding: 9px 13px; border-radius: 3px 12px 12px 12px; font-size: 12px; line-height: 1.6; color: var(--ink-2); }
.preview-cite { display: inline-grid; place-items: center; width: 16px; height: 16px; margin: 0 2px; border-radius: 4px; background: var(--blue-soft); color: var(--blue-ink); border: 1px solid var(--blue-border); font-size: 9px; font-weight: 700; vertical-align: 1px; }
</style>
