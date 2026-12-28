<script setup>
import { onMounted, ref } from 'vue'
import Icon from '../../components/Icon.vue'
import PageHeader from '../../components/PageHeader.vue'
import Modal from '../../components/Modal.vue'
import { api } from '../../lib/api.js'
import { fmtTime } from '../../lib/format.js'
import { auth } from '../../lib/auth.js'
import { toast } from '../../store.js'

const users = ref([])
const loading = ref(true)
const editing = ref(null)
const deleting = ref(null)
const busy = ref(false)
const form = ref(blank())

function blank() {
  return { username: '', display_name: '', password: '', role: 'member', department: '', status: 'active' }
}

onMounted(load)
async function load() {
  loading.value = true
  try { users.value = (await api.users()).users || [] } catch (e) { toast(e.message, 'error') }
  finally { loading.value = false }
}
function openCreate() { form.value = blank(); editing.value = { __new: true } }
function openEdit(u) {
  form.value = { username: u.username, display_name: u.display_name, password: '', role: u.role, department: u.department || '', status: u.status }
  editing.value = u
}
async function save() {
  if (editing.value.__new) {
    if (!form.value.username.trim()) return toast('请填写用户名', 'error')
    if (form.value.password.length < 10) return toast('密码至少 10 位', 'error')
    if (!/[A-Za-z]/.test(form.value.password) || !/\d/.test(form.value.password)) {
      return toast('密码需同时包含字母与数字', 'error')
    }
  } else if (form.value.password) {
    if (form.value.password.length < 10 || !/[A-Za-z]/.test(form.value.password) || !/\d/.test(form.value.password)) {
      return toast('新密码需至少 10 位，且同时包含字母与数字', 'error')
    }
  }
  busy.value = true
  try {
    if (editing.value.__new) {
      await api.createUser({
        username: form.value.username.trim(), display_name: form.value.display_name.trim(),
        password: form.value.password, role: form.value.role, department: form.value.department.trim()
      })
      toast('成员已创建', 'success')
    } else {
      const payload = { display_name: form.value.display_name.trim(), role: form.value.role, department: form.value.department.trim(), status: form.value.status }
      if (form.value.password) payload.password = form.value.password
      await api.updateUser(editing.value.id, payload)
      toast('成员信息已更新', 'success')
    }
    editing.value = null
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
async function remove() {
  if (!deleting.value) return
  busy.value = true
  try {
    await api.deleteUser(deleting.value.id)
    deleting.value = null
    toast('成员已删除', 'success')
    await load()
  } catch (e) { toast(e.message, 'error') }
  finally { busy.value = false }
}
</script>

<template>
  <div class="page-enter" style="display:flex;flex-direction:column;gap:22px">
    <PageHeader eyebrow="ACCESS CONTROL" title="成员管理">
      <template #actions>
        <button class="btn" @click="load"><Icon name="refresh" :size="15" />刷新</button>
        <button class="btn primary" @click="openCreate"><Icon name="plus" :size="15" />新增成员</button>
      </template>
    </PageHeader>

    <section class="table-card card">
      <div class="table-toolbar">
        <div style="display:flex;align-items:center;gap:12px;flex:1"><h2>员工账号与角色</h2><span class="count-pill">{{ users.length }} 位成员</span></div>
        <span class="form-hint">普通员工仅可访问已授权知识库与个人会话；管理员可管理全部内容。</span>
      </div>
      <div class="table-wrap">
        <table class="data-table" style="min-width:820px">
          <thead><tr><th>成员</th><th>账号</th><th>角色</th><th>部门</th><th>状态</th><th>最近登录</th><th style="text-align:right">操作</th></tr></thead>
          <tbody v-if="!loading">
            <tr v-for="u in users" :key="u.id">
              <td><div class="td-file"><div class="perm-avatar" style="width:32px;height:32px;border-radius:10px;font-size:13px">{{ (u.display_name || u.username).slice(0,1) }}</div><div><div style="font-weight:600">{{ u.display_name }}</div><div style="font-size:10.5px;color:var(--muted-2)">创建于 {{ fmtTime(u.created_at) }}</div></div></div></td>
              <td><span class="mono" style="font-size:11.5px">@{{ u.username }}</span></td>
              <td><span class="badge" :class="u.role === 'admin' ? 'violet' : 'blue'">{{ u.role === 'admin' ? '管理员' : '普通员工' }}</span></td>
              <td>{{ u.department || '—' }}</td>
              <td><span class="badge" :class="u.status === 'active' ? 'green' : 'gray'">{{ u.status === 'active' ? '启用' : '停用' }}</span></td>
              <td style="color:var(--muted)">{{ u.last_login_at ? fmtTime(u.last_login_at) : '从未登录' }}</td>
              <td><div class="td-actions">
                <button class="btn xs" @click="openEdit(u)">编辑</button>
                <button class="btn xs danger" :disabled="u.id === auth.user?.id" @click="deleting = u">删除</button>
              </div></td>
            </tr>
            <tr v-if="!users.length"><td colspan="7"><div class="empty-row">还没有成员</div></td></tr>
          </tbody>
          <tbody v-else><tr v-for="i in 3" :key="i"><td colspan="7"><div class="skeleton" style="height:38px" /></td></tr></tbody>
        </table>
      </div>
    </section>

    <Modal v-if="editing" :title="editing.__new ? '新增成员' : '编辑成员'" width="560px" @close="!busy && (editing = null)">
      <div class="form-row">
        <div class="field"><label>账号</label><input v-model="form.username" class="input" :disabled="!editing.__new" placeholder="例如：zhangsan" /></div>
        <div class="field"><label>姓名</label><input v-model="form.display_name" class="input" placeholder="显示名称" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>角色</label><select v-model="form.role" class="select"><option value="member">普通员工</option><option value="admin">管理员</option></select></div>
        <div class="field"><label>部门</label><input v-model="form.department" class="input" placeholder="例如：产品部" /></div>
      </div>
      <div class="form-row">
        <div class="field"><label>{{ editing.__new ? '初始密码' : '重置密码（留空不修改）' }}</label><input v-model="form.password" type="password" class="input" autocomplete="new-password" placeholder="至少 10 位，含字母和数字" /></div>
        <div class="field" v-if="!editing.__new"><label>状态</label><select v-model="form.status" class="select"><option value="active">启用</option><option value="disabled">停用</option></select></div>
      </div>
      <template #footer>
        <button class="btn" :disabled="busy" @click="editing = null">取消</button>
        <button class="btn primary" :disabled="busy" @click="save"><span v-if="busy" class="spin" />保存</button>
      </template>
    </Modal>

    <Modal v-if="deleting" title="删除成员" width="440px" @close="deleting = null">
      <template #desc><p>确认删除成员「{{ deleting.display_name }}」？其历史会话将保留，但账号无法再次登录。</p></template>
      <template #footer>
        <button class="btn" @click="deleting = null">取消</button>
        <button class="btn danger" :disabled="busy" @click="remove">确认删除</button>
      </template>
    </Modal>
  </div>
</template>
