window.VSVeto = {
  data() {
    return {
      rows: [], err: "", ok: "",
      form: { code: "", proposal_id: 1, queue_id: null, reason: "" },
      // 否决号 → 封口态联查（页面据此显示，禁止只改文案）
      seal: {},
      vetoAudit: []
    };
  },
  async mounted(){ await this.load(); },
  methods: {
    async load(){
      try{
        this.rows = await VSApi.vetoes();
        this.vetoAudit = await VSApi.vetoAudit();
        this.err="";
        await this.loadSeals();
      } catch(e){ this.err=e.message; }
    },
    async loadSeals(){
      const map = {};
      for (const r of this.rows) {
        try{
          const p = await VSApi.getProposal(r.proposal_id);
          map[r.code] = {
            status: p.status,
            sealed: !!p.sealed,
            timelock: (p.timelock || []).map(q => q.status).join("/") || "-"
          };
        }catch(e){ map[r.code] = { status: "?", sealed: false, timelock: "?" }; }
      }
      this.seal = map;
    },
    async run(){
      const body = Object.assign({}, this.form);
      if (body.queue_id === "" || body.queue_id === null) delete body.queue_id;
      try{
        await VSApi.veto(body);
        this.ok = `已落正式否决：${body.code}`;
        this.err = "";
        await this.load();
      } catch(e){
        // 拒写即整笔不落痕：页面必须显式报红，不得假装已封口
        this.ok = "";
        this.err = e.message;
      }
    },
  },
  template: `
  <div>
    <div class="msg err" v-if="err">{{ err }}</div>
    <div class="msg" v-if="ok">{{ ok }}</div>
    <div class="panel">
      <h2>监护否决</h2>
      <div class="form-row">
        <div class="field"><label>否决号</label><input v-model="form.code" /></div>
        <div class="field"><label>提案 ID</label><input type="number" v-model.number="form.proposal_id" /></div>
        <div class="field"><label>时锁 ID（可选）</label><input type="number" v-model.number="form.queue_id" /></div>
      </div>
      <div class="field"><label>原因</label><textarea v-model="form.reason"></textarea></div>
      <button class="btn" @click="run">否决并封口</button>
      <p class="msg">否决须同事务落正式记录并改提案为 vetoed；绑定时锁一并封口。</p>
    </div>
    <div class="panel">
      <h2>否决记录 · 封口态联查</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>否决号</th><th>提案</th><th>队列</th><th>监护</th><th>原因</th><th>提案态</th><th>时锁态</th><th>封口</th></tr></thead>
          <tbody>
            <tr v-for="r in rows" :key="r.id">
              <td>{{ r.code }}</td><td>{{ r.proposal_id }}</td><td>{{ r.queue_id }}</td><td>{{ r.guardian }}</td><td>{{ r.reason }}</td>
              <td><span class="tag">{{ seal[r.code] ? seal[r.code].status : '-' }}</span></td>
              <td>{{ seal[r.code] ? seal[r.code].timelock : '-' }}</td>
              <td>
                <span class="tag" :class="seal[r.code] && seal[r.code].sealed ? 'ok' : 'bad'">
                  {{ seal[r.code] && seal[r.code].sealed ? '已封口' : '未封口' }}
                </span>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
    <div class="panel">
      <h2>否决审计 · 落痕与争用</h2>
      <div class="table-wrap">
        <table>
          <thead><tr><th>审计号</th><th>动作</th><th>对象（否决号）</th><th>经办</th><th>详情</th></tr></thead>
          <tbody>
            <tr v-for="a in vetoAudit" :key="a.id">
              <td>{{ a.code }}</td>
              <td><span class="tag" :class="a.action==='veto.create'?'ok':'warn'">{{ a.action }}</span></td>
              <td>{{ a.target }}</td><td>{{ a.actor }}</td><td>{{ a.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>`
};
