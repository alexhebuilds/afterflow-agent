<script setup lang="ts">
import { ref } from 'vue'
import { RouterLink, useRoute, useRouter } from 'vue-router'
import { ArrowRight, LockKeyhole } from '@lucide/vue'
import { usePortal } from './store'
const portal = usePortal()
const route = useRoute()
const router = useRouter()
const mode = ref<'login' | 'register'>('login')
const email = ref('')
const password = ref('')
const name = ref('')
const error = ref('')
const busy = ref(false)
async function submit() {
  busy.value = true; error.value = ''
  try {
    await portal.authenticate(mode.value, { email: email.value, password: password.value, name: name.value })
    password.value = ''
    if (route.query.staff && portal.identity?.role !== 'seller') {
      error.value = '当前账号是买家账号，没有工作人员权限。'; return
    }
    const target = portal.identity?.role === 'seller' ? '/agent' : '/'
    await router.push(target)
  } catch (e) { error.value = (e as Error).message }
  finally { busy.value = false }
}
</script>
<template>
  <div class="auth-page page">
    <div><div class="eyebrow">ONE ACCOUNT / YOUR SERVICES</div><h1>{{ route.query.staff ? '进入卖家工作台' : '让服务继续，随时随地。' }}</h1><p>服务进度、沟通记录和材料随账号保存。<br>工作人员使用同一账号处理服务与维护知识。</p></div>
    <form class="panel auth-form" @submit.prevent="submit">
      <LockKeyhole :size="27" :stroke-width="1.5" /><h2>{{ mode === 'login' ? '登录账号' : '创建买家账号' }}</h2>
      <div v-if="!route.query.staff" class="tabs"><button type="button" :class="{ active: mode === 'login' }" @click="mode = 'login'">登录</button><button type="button" :class="{ active: mode === 'register' }" @click="mode = 'register'">注册</button></div>
      <label v-if="mode === 'register'">如何称呼你<input v-model="name" required maxlength="80" autocomplete="name"></label>
      <label>邮箱<input v-model="email" type="email" required autocomplete="username" maxlength="254"></label>
      <label>密码<input v-model="password" type="password" required minlength="10" maxlength="128" :autocomplete="mode === 'login' ? 'current-password' : 'new-password'"></label>
      <p class="form-hint">{{ mode === 'register' ? '至少 10 位。此原型使用本地账号，邮箱仅作登录名。' : '工作人员账号由项目管理员开通。' }}</p>
      <p v-if="error" class="error" role="alert">{{ error }}</p>
      <button class="button primary full" :disabled="busy">{{ busy ? '正在提交…' : mode === 'login' ? '登录' : '创建账号' }}<ArrowRight :size="17" /></button>
      <RouterLink to="/" class="text-link">返回服务首页</RouterLink>
    </form>
  </div>
</template>
