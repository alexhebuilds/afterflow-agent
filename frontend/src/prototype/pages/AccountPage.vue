<script setup lang="ts">
import { reactive } from 'vue'
import { Bell, MapPin, Save, ShieldCheck, Trash2, UserRound } from '@lucide/vue'
import { usePrototypeStore } from '../store'

const store = usePrototypeStore()
const form = reactive({ ...store.profile })

function save() {
  store.saveProfile({ ...form })
}

function removeAddress() {
  if (!window.confirm('确认删除当前示例地址？')) return
  form.address = ''
  save()
}
</script>

<template>
  <div class="pt-page pt-account-page">
    <header class="pt-page-heading compact">
      <div>
        <p class="pt-kicker">ACCOUNT</p>
        <h1>账户与地址</h1>
        <p>用于服务联系、寄修和退换货确认。原型信息仅保存在当前浏览器。</p>
      </div>
    </header>

    <form class="pt-account-layout" @submit.prevent="save">
      <nav aria-label="账户设置">
        <a class="active" href="#profile"><UserRound :size="18" /> 个人资料</a>
        <a href="#address"><MapPin :size="18" /> 常用地址</a>
        <a href="#preference"><Bell :size="18" /> 通知偏好</a>
      </nav>

      <div>
        <section id="profile">
          <div class="pt-form-heading"><div><h2>个人资料</h2><p>服务中的称呼与必要联系方式。</p></div><ShieldCheck :size="21" /></div>
          <div class="pt-form-grid">
            <label>称呼<input v-model="form.name" required></label>
            <label>手机号<input v-model="form.phone" required></label>
            <label class="wide">邮箱<input v-model="form.email" type="email" required></label>
          </div>
        </section>

        <section id="address">
          <div class="pt-form-heading"><div><h2>常用地址</h2><p>仅在确认寄修、换货或退货方案时使用。</p></div><MapPin :size="21" /></div>
          <label>地址<textarea v-model="form.address" rows="3" placeholder="省 / 市 / 区 / 街道 / 门牌号" /></label>
          <button v-if="form.address" type="button" class="pt-danger-link" @click="removeAddress"><Trash2 :size="15" /> 删除地址</button>
        </section>

        <section id="preference">
          <div class="pt-form-heading"><div><h2>通知偏好</h2><p>服务状态变化和需要你操作时发送提醒。</p></div><Bell :size="21" /></div>
          <label class="pt-toggle-row">
            <span><strong>服务进度通知</strong><small>包括人工回复、方案确认与业务回执。</small></span>
            <input v-model="form.notifications" type="checkbox" role="switch">
          </label>
        </section>

        <div class="pt-sticky-save">
          <span>修改仅影响本地原型数据</span>
          <button class="pt-button primary" type="submit"><Save :size="17" /> 保存修改</button>
        </div>
      </div>
    </form>
  </div>
</template>
