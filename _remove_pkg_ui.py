from pathlib import Path
p = Path(r"D:\加氢裂化\causalflow_mvp\streamlit_app.py")
text = p.read_text(encoding="utf-8")
start = text.index('            st.divider()\n            st.markdown("**给大模型（TimesFM / Chronos）**")')
end = text.index('        # one-click package', start)
new = '''            st.divider()
            st.markdown("**给大模型：model_ready.json**")
            if not model_ready_path.exists():
                st.warning("当前版本没有 model_ready.json。请用新版本重新锁定一次。")
            else:
                mr = json.loads(model_ready_path.read_text(encoding="utf-8"))
                c1, c2, c3 = st.columns(3)
                c1.metric("协变量数", mr.get("n_covariates", 0))
                c2.metric("采样频率", f"{mr.get('freq_min', '—')} min")
                c3.metric("图版本", mr.get("graph_version", "—"))
                with st.expander("查看 model_ready.json 协变量", expanded=False):
                    cov = pd.DataFrame(mr.get("covariates", []))
                    if len(cov):
                        cols = [c for c in ["tag", "index", "role", "weight", "lag_low_steps", "lag_high_steps"] if c in cov.columns]
                        st.dataframe(cov[cols], use_container_width=True, hide_index=True, height=220)
                st.download_button("下载 model_ready.json", model_ready_path.read_bytes(),
                                   file_name="model_ready.json", key="dl_model_ready_main", use_container_width=True)

'''
text = text[:start] + new + text[end:]
p.write_text(text, encoding="utf-8")
print("removed package block")
