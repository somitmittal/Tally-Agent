// TallyBridge Connector — single-file Windows exe (also builds for
// Linux/macOS). Outbound-only agent that runs next to TallyPrime:
// pair with a one-time code, heartbeat, claim signed jobs, execute
// them against the local Tally XML gateway, report results.
// No listening socket. Tokens are never printed.
package main

import (
	"bufio"
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"time"
)

const defaultServer = "https://tallybridge-demo.onrender.com"

type Agent struct {
	Server   string
	TallyURL string
	State    map[string]any
	Path     string
	Client   *http.Client
}

type JobError struct {
	Msg       string
	Retryable bool
}

func (e *JobError) Error() string { return e.Msg }

// ---------- state ----------
func statePath() string {
	if p := os.Getenv("BRIDGE_AGENT_STATE"); p != "" {
		return p
	}
	home, _ := os.UserHomeDir()
	return filepath.Join(home, ".bridge-ai", "agent-state.json")
}

func loadState(path string) map[string]any {
	st := map[string]any{"processed": map[string]any{}, "seen_nonces": map[string]any{}}
	data, err := os.ReadFile(path)
	if err == nil {
		var loaded map[string]any
		if json.Unmarshal(data, &loaded) == nil {
			st = loaded
		}
	}
	if _, ok := st["processed"]; !ok {
		st["processed"] = map[string]any{}
	}
	if _, ok := st["seen_nonces"]; !ok {
		st["seen_nonces"] = map[string]any{}
	}
	return st
}

func (a *Agent) save() error {
	dir := filepath.Dir(a.Path)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return err
	}
	data, _ := json.Marshal(a.State)
	tmp := a.Path + ".tmp"
	if err := os.WriteFile(tmp, data, 0o600); err != nil {
		return err
	}
	if err := os.Rename(tmp, a.Path); err != nil {
		return err
	}
	_ = os.Chmod(a.Path, 0o600)
	return nil
}

func (a *Agent) paired() bool {
	t, _ := a.State["agent_token"].(string)
	return t != ""
}

// ---------- transport ----------
func (a *Agent) request(path string, body map[string]any, auth bool) (map[string]any, error) {
	raw, _ := json.Marshal(body)
	req, err := http.NewRequest("POST", a.Server+path, bytes.NewReader(raw))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json")
	if auth {
		token, _ := a.State["agent_token"].(string)
		if token == "" {
			return nil, fmt.Errorf("connector is not paired yet")
		}
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := a.Client.Do(req)
	if err != nil {
		return nil, fmt.Errorf("cannot reach TallyBridge server (%T)", err)
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(resp.Body, 4<<20))
	var payload map[string]any
	_ = json.Unmarshal(data, &payload)
	if resp.StatusCode >= 400 {
		msg := fmt.Sprintf("server returned HTTP %d", resp.StatusCode)
		if e, ok := payload["error"].(map[string]any); ok {
			if m, ok := e["message"].(string); ok && m != "" {
				msg = m
			}
		}
		return nil, fmt.Errorf("%s", msg)
	}
	if payload == nil {
		payload = map[string]any{}
	}
	return payload, nil
}

func (a *Agent) pair(code, name string) error {
	code = strings.TrimSpace(code)
	if code == "" {
		return fmt.Errorf("pairing code is required")
	}
	payload, err := a.request("/api/platform/agent/pair",
		map[string]any{"pairing_code": code, "agent_name": name}, false)
	if err != nil {
		return err
	}
	for _, f := range []string{"agent_id", "agent_token", "signing_key_hex", "workspace_id"} {
		if s, _ := payload[f].(string); s == "" {
			return fmt.Errorf("pairing response was incomplete")
		}
	}
	for _, f := range []string{"agent_id", "agent_token", "signing_key_hex", "workspace_id", "allowed_companies"} {
		a.State[f] = payload[f]
	}
	a.State["paired_at"] = time.Now().UTC().Format(time.RFC3339)
	a.State["server_url"] = a.Server
	return a.save()
}

func (a *Agent) heartbeat() (map[string]any, error) {
	payload, err := a.request("/api/platform/agent/heartbeat", map[string]any{"meta": map[string]any{}}, true)
	if err != nil {
		return nil, err
	}
	if ac, ok := payload["allowed_companies"]; ok && ac != nil {
		a.State["allowed_companies"] = ac
		_ = a.save()
	}
	return payload, nil
}

// ---------- canonical JSON (must match Python json.dumps sort_keys) ----------
func canonical(v any, buf *bytes.Buffer) {
	switch t := v.(type) {
	case nil:
		buf.WriteString("null")
	case bool:
		if t {
			buf.WriteString("true")
		} else {
			buf.WriteString("false")
		}
	case json.Number:
		buf.WriteString(t.String())
	case float64:
		if t == math.Trunc(t) && math.Abs(t) < 1e15 {
			buf.WriteString(strconv.FormatInt(int64(t), 10))
		} else {
			buf.WriteString(strconv.FormatFloat(t, 'g', -1, 64))
		}
	case string:
		enc := json.NewEncoder(buf)
		enc.SetEscapeHTML(false)
		b, _ := json.Marshal(t)
		// json.Marshal escapes <>& by default in strings? No: Marshal
		// escapes HTML. Undo those three escapes to match Python.
		s := string(b)
		s = strings.ReplaceAll(s, "\\u003c", "<")
		s = strings.ReplaceAll(s, "\\u003e", ">")
		s = strings.ReplaceAll(s, "\\u0026", "&")
		buf.WriteString(s)
		_ = enc
	case []any:
		buf.WriteByte('[')
		for i, e := range t {
			if i > 0 {
				buf.WriteByte(',')
			}
			canonical(e, buf)
		}
		buf.WriteByte(']')
	case map[string]any:
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		buf.WriteByte('{')
		for i, k := range keys {
			if i > 0 {
				buf.WriteByte(',')
			}
			canonical(k, buf)
			buf.WriteByte(':')
			canonical(t[k], buf)
		}
		buf.WriteByte('}')
	default:
		b, _ := json.Marshal(t)
		buf.Write(b)
	}
}

func decodeUseNumber(data []byte) (any, error) {
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	var v any
	err := dec.Decode(&v)
	return v, err
}

// ---------- job verification + run ----------
func (a *Agent) verify(claimed map[string]any) (map[string]any, error) {
	envelope, _ := claimed["envelope"].(map[string]any)
	sig, _ := claimed["signature"].(string)
	if envelope == nil || sig == "" {
		return nil, fmt.Errorf("malformed job claim response")
	}
	keyHex, _ := a.State["signing_key_hex"].(string)
	key, err := hex.DecodeString(keyHex)
	if err != nil {
		return nil, fmt.Errorf("signing key unreadable; re-pair the connector")
	}
	// Re-decode envelope with UseNumber for exact canonical form.
	rawEnv, _ := json.Marshal(envelope)
	envVal, _ := decodeUseNumber(rawEnv)
	var buf bytes.Buffer
	canonical(envVal, &buf)
	mac := hmac.New(sha256.New, key)
	mac.Write(buf.Bytes())
	expected := hex.EncodeToString(mac.Sum(nil))
	if !hmac.Equal([]byte(expected), []byte(strings.ToLower(strings.TrimSpace(sig)))) {
		return nil, fmt.Errorf("job signature verification failed; refusing to run it")
	}
	if envelope["workspace_id"] != a.State["workspace_id"] {
		return nil, fmt.Errorf("job belongs to a different workspace; refusing")
	}
	allowed := map[string]bool{}
	if ac, ok := a.State["allowed_companies"].([]any); ok {
		for _, c := range ac {
			allowed[fmt.Sprint(c)] = true
		}
	}
	if !allowed[fmt.Sprint(envelope["company_id"])] {
		return nil, fmt.Errorf("job company is not in this agent's ACL; refusing")
	}
	leaseStr, _ := envelope["lease_expires_at"].(string)
	lease, err := time.Parse(time.RFC3339, strings.Replace(leaseStr, "Z", "+00:00", 1))
	if err != nil || !lease.After(time.Now().UTC()) {
		return nil, fmt.Errorf("job lease already expired; refusing to run it")
	}
	nonce, _ := envelope["nonce"].(string)
	seen, _ := a.State["seen_nonces"].(map[string]any)
	if nonce != "" && seen != nil {
		if prev, ok := seen[nonce]; ok && fmt.Sprint(prev) != fmt.Sprint(envelope["job_id"]) {
			return nil, fmt.Errorf("job nonce replay detected; refusing")
		}
	}
	if _, ok := envelope["payload"].(map[string]any); !ok {
		return nil, fmt.Errorf("job payload is not an object; refusing")
	}
	return envelope, nil
}

func (a *Agent) runOnce() (string, error) {
	hb, err := a.heartbeat()
	if err != nil {
		return "", err
	}
	claimedPayload, err := a.request("/api/platform/agent/jobs/claim",
		map[string]any{"lease_seconds": 120}, true)
	if err != nil {
		return "", err
	}
	claimed, _ := claimedPayload["job"].(map[string]any)
	if claimed == nil {
		return fmt.Sprintf("idle (queued=%v)", hb["queued_jobs"]), nil
	}
	envelope, err := a.verify(claimed)
	if err != nil {
		return "", err
	}
	jobID := fmt.Sprint(envelope["job_id"])
	seen, _ := a.State["seen_nonces"].(map[string]any)
	if seen == nil {
		seen = map[string]any{}
		a.State["seen_nonces"] = seen
	}
	if nonce, _ := envelope["nonce"].(string); nonce != "" {
		seen[nonce] = jobID
	}
	processed, _ := a.State["processed"].(map[string]any)
	if processed == nil {
		processed = map[string]any{}
		a.State["processed"] = processed
	}
	if cached, ok := processed[jobID].(map[string]any); ok &&
		cached["idempotency_key"] == envelope["idempotency_key"] {
		_ = a.save()
		_, err := a.request("/api/platform/agent/jobs/"+jobID+"/complete",
			map[string]any{"result": cached["result"]}, true)
		if err != nil {
			return "", err
		}
		return "completed (replayed) " + jobID, nil
	}
	result, execErr := a.execute(envelope)
	if execErr != nil {
		_ = a.save()
		attempt := 1
		if f, ok := envelope["attempt"].(float64); ok && f > 1 {
			attempt = int(f)
		}
		backoff := 5 * attempt
		if backoff > 15 {
			backoff = 15
		}
		_, _ = a.request("/api/platform/agent/jobs/"+jobID+"/fail", map[string]any{
			"error":           truncate(execErr.Msg, 1000),
			"retryable":       execErr.Retryable,
			"backoff_seconds": backoff,
		}, true)
		return "failed " + jobID + ": " + execErr.Msg, nil
	}
	processed[jobID] = map[string]any{
		"idempotency_key": envelope["idempotency_key"],
		"result":          result,
		"completed_at":    time.Now().UTC().Format(time.RFC3339),
	}
	// prune to last 500
	if len(processed) > 500 {
		keys := make([]string, 0, len(processed))
		for k := range processed {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys[:len(processed)-500] {
			delete(processed, k)
		}
	}
	if err := a.save(); err != nil {
		return "", err
	}
	if _, err := a.request("/api/platform/agent/jobs/"+jobID+"/complete",
		map[string]any{"result": result}, true); err != nil {
		return "", err
	}
	return "completed " + jobID, nil
}

func truncate(s string, n int) string {
	if len(s) > n {
		return s[:n]
	}
	return s
}

// ---------- Tally executor ----------
func xmlEscape(s string) string {
	r := strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;",
		`"`, "&quot;", "'", "&apos;")
	return r.Replace(s)
}

func (a *Agent) tallyPost(xmlPayload string, timeout time.Duration) (string, error) {
	client := &http.Client{Timeout: timeout}
	req, err := http.NewRequest("POST", a.TallyURL, strings.NewReader(xmlPayload))
	if err != nil {
		return "", err
	}
	req.Header.Set("Content-Type", "text/xml;charset=utf-8")
	resp, err := client.Do(req)
	if err != nil {
		return "", &JobError{Msg: "TallyPrime was not reachable on the connector PC. Open TallyPrime with your company open, check the connector is running, then re-post. Nothing was posted.", Retryable: true}
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(resp.Body, 8<<20))
	if resp.StatusCode != 200 {
		return "", &JobError{Msg: fmt.Sprintf("Tally gateway returned HTTP %d.", resp.StatusCode), Retryable: true}
	}
	return string(data), nil
}

func (a *Agent) tallyConnected() bool {
	probe := "<ENVELOPE><HEADER><TALLYREQUEST>Export Data</TALLYREQUEST></HEADER><BODY><EXPORTDATA><REQUESTDESC><REPORTNAME>List of Accounts</REPORTNAME></REQUESTDESC></EXPORTDATA></BODY></ENVELOPE>"
	resp, err := a.tallyPost(probe, 2*time.Second)
	return err == nil && (strings.Contains(resp, "<ENVELOPE") || strings.Contains(resp, "Tally"))
}

var (
	reCompany = regexp.MustCompile(`(?s)<COMPANY[^>]*\bNAME="([^"]*)"`)
	reLedger  = regexp.MustCompile(`(?s)<LEDGER[^>]*\bNAME="([^"]*)"`)
	reDSP     = regexp.MustCompile(`(?s)<DSPACCNAME>([^<]*)</DSPACCNAME>`)
)

func tagCount(xmlText, tag string) int {
	re := regexp.MustCompile(`(?s)<` + tag + `>([^<]*)</` + tag + `>`)
	m := re.FindStringSubmatch(xmlText)
	if m == nil {
		return 0
	}
	n, _ := strconv.Atoi(strings.TrimSpace(m[1]))
	return n
}

func tagErrors(xmlText string) string {
	var errs []string
	for _, tag := range []string{"LINEERROR", "DESCRIPTION", "ERROR"} {
		re := regexp.MustCompile(`(?s)<` + tag + `>([^<]*)</` + tag + `>`)
		for _, m := range re.FindAllStringSubmatch(xmlText, -1) {
			if s := strings.TrimSpace(m[1]); s != "" {
				errs = append(errs, s)
			}
		}
	}
	return strings.Join(errs, "; ")
}

func companyTag(company string) string {
	if company == "" {
		return ""
	}
	return "<SVCURRENTCOMPANY>" + xmlEscape(company) + "</SVCURRENTCOMPANY>"
}

func (a *Agent) listCompanies() []map[string]any {
	req := `<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE><ID>CompanyColl</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT></STATICVARIABLES><TDL><TDLMESSAGE><COLLECTION NAME="CompanyColl"><TYPE>Company</TYPE><FETCH>NAME,STARTINGAT,ENDINGAT,BOOKSFROM</FETCH></COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>`
	resp, err := a.tallyPost(req, 30*time.Second)
	if err != nil {
		return nil
	}
	var out []map[string]any
	seen := map[string]bool{}
	for _, m := range reCompany.FindAllStringSubmatch(resp, -1) {
		name := strings.TrimSpace(htmlUnescape(m[1]))
		if name != "" && !seen[name] {
			seen[name] = true
			out = append(out, map[string]any{"name": name})
		}
	}
	return out
}

func htmlUnescape(s string) string {
	r := strings.NewReplacer("&amp;", "&", "&lt;", "<", "&gt;", ">",
		"&quot;", `"`, "&apos;", "'")
	return r.Replace(s)
}

func (a *Agent) fetchMasters(company string) []string {
	set := map[string]bool{}
	req := `<ENVELOPE><HEADER><VERSION>1</VERSION><TALLYREQUEST>Export</TALLYREQUEST><TYPE>Collection</TYPE><ID>AllLedgersCollection</ID></HEADER><BODY><DESC><STATICVARIABLES><SVEXPORTFORMAT>$$SysName:XML</SVEXPORTFORMAT>` +
		companyTag(company) +
		`</STATICVARIABLES><TDL><TDLMESSAGE><COLLECTION NAME="AllLedgersCollection"><TYPE>Ledger</TYPE><FETCH>NAME,PARENT</FETCH></COLLECTION></TDLMESSAGE></TDL></DESC></BODY></ENVELOPE>`
	if resp, err := a.tallyPost(req, 60*time.Second); err == nil {
		for _, m := range reLedger.FindAllStringSubmatch(resp, -1) {
			if n := strings.TrimSpace(htmlUnescape(m[1])); n != "" {
				set[n] = true
			}
		}
	}
	if len(set) == 0 {
		req2 := `<ENVELOPE><HEADER><TALLYREQUEST>Export Data</TALLYREQUEST></HEADER><BODY><EXPORTDATA><REQUESTDESC><REPORTNAME>List of Accounts</REPORTNAME><STATICVARIABLES><ACCOUNTTYPE>All Ledgers</ACCOUNTTYPE>` +
			companyTag(company) +
			`</STATICVARIABLES></REQUESTDESC></EXPORTDATA></BODY></ENVELOPE>`
		if resp, err := a.tallyPost(req2, 60*time.Second); err == nil {
			for _, m := range reLedger.FindAllStringSubmatch(resp, -1) {
				if n := strings.TrimSpace(htmlUnescape(m[1])); n != "" {
					set[n] = true
				}
			}
			for _, m := range reDSP.FindAllStringSubmatch(resp, -1) {
				if n := strings.TrimSpace(htmlUnescape(m[1])); n != "" {
					set[n] = true
				}
			}
		}
	}
	out := make([]string, 0, len(set))
	for n := range set {
		out = append(out, n)
	}
	sort.Strings(out)
	return out
}

func (a *Agent) createLedger(company, name, parent string) (map[string]any, error) {
	if parent == "" {
		parent = "Sundry Creditors"
	}
	req := `<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>All Masters</REPORTNAME><STATICVARIABLES>` +
		companyTag(company) +
		`</STATICVARIABLES></REQUESTDESC><REQUESTDATA><TALLYMESSAGE xmlns:UDF="TallyUDF"><LEDGER NAME="` +
		xmlEscape(name) + `" ACTION="Create"><NAME.LIST><NAME>` + xmlEscape(name) +
		`</NAME></NAME.LIST><PARENT>` + xmlEscape(parent) +
		`</PARENT><ISBILLWISEON>No</ISBILLWISEON><ISCOSTCENTRESON>No</ISCOSTCENTRESON></LEDGER></TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>`
	resp, err := a.tallyPost(req, 60*time.Second)
	if err != nil {
		return nil, err
	}
	created, altered := tagCount(resp, "CREATED"), tagCount(resp, "ALTERED")
	combined, errors := tagCount(resp, "COMBINED"), tagCount(resp, "ERRORS")
	if errors == 0 && (created > 0 || altered > 0 || combined > 0) {
		return map[string]any{"status": "SUCCESS", "created": created > 0,
			"already_existed": created == 0}, nil
	}
	msg := tagErrors(resp)
	if msg == "" {
		msg = "Failed to create ledger."
	}
	return nil, &JobError{Msg: msg, Retryable: false}
}

type entry struct {
	Ledger string
	Amount float64
	Parent string
}

func paise(value float64) (int64, bool) {
	if math.IsNaN(value) || math.IsInf(value, 0) || math.Abs(value) >= 1e13 {
		return 0, false
	}
	scaled := int64(math.Round(value * 100))
	return scaled, float64(scaled)/100 == value
}

func normaliseEntries(voucher map[string]any) ([]entry, error) {
	raw, _ := voucher["entries"].([]any)
	var entries []entry
	var sum int64
	for _, e := range raw {
		em, _ := e.(map[string]any)
		if em == nil {
			return nil, &JobError{Msg: "Voucher entry is not an object.", Retryable: false}
		}
		ledger := strings.TrimSpace(fmt.Sprint(em["ledger"]))
		if ledger == "" || ledger == "<nil>" {
			return nil, &JobError{Msg: "Voucher entry has no ledger name.", Retryable: false}
		}
		var amount float64
		if v, ok := em["amount"]; ok && v != nil {
			f, ok := v.(float64)
			if !ok {
				return nil, &JobError{Msg: "Voucher entry amount is not a number.", Retryable: false}
			}
			amount = f
		} else {
			credit, hasCredit := em["credit"].(float64)
			debit, hasDebit := em["debit"].(float64)
			if (!hasCredit && em["credit"] != nil) || (!hasDebit && em["debit"] != nil) ||
				credit < 0 || debit < 0 || (credit != 0 && debit != 0) {
				return nil, &JobError{Msg: "Use one numeric debit or credit per line."}
			}
			amount = credit - debit
		}
		cents, ok := paise(amount)
		if !ok {
			return nil, &JobError{Msg: "Invalid amount. Use at most two decimal places."}
		}
		if (cents > 0 && sum > math.MaxInt64-cents) || (cents < 0 && sum < math.MinInt64-cents) {
			return nil, &JobError{Msg: "Voucher total is too large."}
		}
		sum += cents
		if amount == 0 {
			continue
		}
		parent, _ := em["parent_group"].(string)
		entries = append(entries, entry{Ledger: ledger,
			Amount: amount, Parent: parent})
	}
	if len(entries) < 2 {
		return nil, &JobError{Msg: "Voucher needs at least two entry lines.", Retryable: false}
	}
	if sum != 0 {
		return nil, &JobError{Msg: "Voucher debits and credits do not balance; nothing was posted.", Retryable: false}
	}
	return entries, nil
}

func (a *Agent) postVoucher(company string, voucher map[string]any,
	entries []entry, isOptional bool, reference string) (map[string]any, error) {
	party, _ := voucher["party_ledger"].(string)
	if party == "" {
		party, _ = voucher["party"].(string)
	}
	found := false
	for _, e := range entries {
		if e.Ledger == party {
			found = true
		}
	}
	if !found {
		party = entries[0].Ledger
	}
	date := strings.ReplaceAll(fmt.Sprint(voucher["date"]), "-", "")
	if len(date) != 8 {
		return nil, &JobError{Msg: "Voucher date must be YYYYMMDD; nothing was posted.", Retryable: false}
	}
	vtype, _ := voucher["voucher_type"].(string)
	if vtype == "" {
		vtype, _ = voucher["type"].(string)
	}
	if vtype == "" {
		vtype = "Journal"
	}
	narration, _ := voucher["narration"].(string)
	if narration == "" {
		narration = "Imported via Bridge AI"
	}
	vnumber, _ := voucher["voucher_number"].(string)
	sorted := append([]entry{}, entries...)
	sort.Slice(sorted, func(i, j int) bool { return sorted[i].Amount < sorted[j].Amount })
	var lines strings.Builder
	for _, e := range sorted {
		deemed := "No"
		if e.Amount < 0 {
			deemed = "Yes"
		}
		bill := ""
		if strings.EqualFold(strings.TrimSpace(e.Ledger), strings.TrimSpace(party)) {
			bill = fmt.Sprintf("<BILLALLOCATIONS.LIST><NAME>%s</NAME><BILLTYPE>On Account</BILLTYPE><AMOUNT>%.2f</AMOUNT></BILLALLOCATIONS.LIST>",
				xmlEscape(party), e.Amount)
		}
		fmt.Fprintf(&lines, "<ALLLEDGERENTRIES.LIST><LEDGERNAME>%s</LEDGERNAME><ISDEEMEDPOSITIVE>%s</ISDEEMEDPOSITIVE><AMOUNT>%.2f</AMOUNT><NARRATION>%s</NARRATION>%s</ALLLEDGERENTRIES.LIST>",
			xmlEscape(e.Ledger), deemed, e.Amount, xmlEscape(narration), bill)
	}
	optional := "No"
	if isOptional {
		optional = "Yes"
	}
	vnumTag, refTag := "", ""
	if vnumber != "" {
		vnumTag = "<VOUCHERNUMBER>" + xmlEscape(vnumber) + "</VOUCHERNUMBER>"
	}
	if reference != "" {
		refTag = "<REFERENCE>" + xmlEscape(reference) + "</REFERENCE>"
	}
	req := `<ENVELOPE><HEADER><TALLYREQUEST>Import Data</TALLYREQUEST></HEADER><BODY><IMPORTDATA><REQUESTDESC><REPORTNAME>Vouchers</REPORTNAME><STATICVARIABLES>` +
		companyTag(company) +
		`</STATICVARIABLES></REQUESTDESC><REQUESTDATA><TALLYMESSAGE xmlns:UDF="TallyUDF"><VOUCHER VCHTYPE="` +
		xmlEscape(vtype) + `" ACTION="Create" OBJVIEW="Accounting Voucher View"><DATE>` +
		xmlEscape(date) + `</DATE><EFFECTIVEDATE>` + xmlEscape(date) +
		`</EFFECTIVEDATE><VOUCHERTYPENAME>` + xmlEscape(vtype) + `</VOUCHERTYPENAME>` +
		vnumTag + refTag + `<PARTYLEDGERNAME>` + xmlEscape(party) +
		`</PARTYLEDGERNAME><PERSISTEDVIEW>Accounting Voucher View</PERSISTEDVIEW><NARRATION>` +
		xmlEscape(narration) + `</NARRATION><ISOPTIONAL>` + optional +
		`</ISOPTIONAL>` + lines.String() +
		`</VOUCHER></TALLYMESSAGE></REQUESTDATA></IMPORTDATA></BODY></ENVELOPE>`
	resp, err := a.tallyPost(req, 120*time.Second)
	if err != nil {
		return nil, err
	}
	created, altered, errors := tagCount(resp, "CREATED"), tagCount(resp, "ALTERED"), tagCount(resp, "ERRORS")
	if created == 1 && altered == 0 && errors == 0 && tagErrors(resp) == "" {
		return map[string]any{"status": "SUCCESS",
			"message": "Voucher created successfully in Tally."}, nil
	}
	msg := tagErrors(resp)
	if msg == "" {
		msg = "Tally rejected this voucher."
	}
	return nil, &JobError{Msg: msg, Retryable: false}
}

func (a *Agent) execute(envelope map[string]any) (map[string]any, *JobError) {
	jobType, _ := envelope["job_type"].(string)
	company := strings.TrimSpace(fmt.Sprint(envelope["company_id"]))
	if company == "<nil>" {
		company = ""
	}
	payload, _ := envelope["payload"].(map[string]any)
	if pc, _ := payload["company"].(string); pc != "" && company != "" && pc != company {
		return nil, &JobError{Msg: "Job payload company does not match the authorised company; refusing.", Retryable: false}
	}
	if pc, _ := payload["company_id"].(string); pc != "" && company != "" && pc != company {
		return nil, &JobError{Msg: "Job payload company does not match the authorised company; refusing.", Retryable: false}
	}
	wrap := func(v map[string]any, err error) (map[string]any, *JobError) {
		if err != nil {
			if je, ok := err.(*JobError); ok {
				return nil, je
			}
			return nil, &JobError{Msg: err.Error(), Retryable: true}
		}
		return v, nil
	}
	if jobType == "tally.masters" || jobType == "tally.create_ledger" || jobType == "tally.post_voucher" {
		companies := a.listCompanies()
		open := false
		for _, c := range companies {
			if company != "" && c["name"] == company {
				open = true
				break
			}
		}
		if !open {
			return nil, &JobError{Msg: "Open the selected company in TallyPrime, then retry.", Retryable: len(companies) == 0}
		}
	}
	switch jobType {
	case "ping", "tally.ping":
		connected := a.tallyConnected()
		var companies []any
		if connected {
			for _, c := range a.listCompanies() {
				companies = append(companies, c["name"])
			}
		}
		return map[string]any{"ok": connected, "company_id": company,
			"companies_open": companies}, nil
	case "tally.companies":
		if !a.tallyConnected() {
			return nil, &JobError{Msg: "TallyPrime was not reachable on the connector PC. Open TallyPrime with your company open, then retry.", Retryable: true}
		}
		return map[string]any{"companies": a.listCompanies()}, nil
	case "tally.masters":
		masters := a.fetchMasters(company)
		if len(masters) == 0 && !a.tallyConnected() {
			return nil, &JobError{Msg: "TallyPrime was not reachable on the connector PC, so ledger masters could not sync. Open TallyPrime with your company open; sync retries automatically.", Retryable: true}
		}
		return map[string]any{"company_id": company, "masters": masters,
			"count": len(masters)}, nil
	case "tally.create_ledger":
		name := strings.TrimSpace(fmt.Sprint(payload["name"]))
		if name == "" || name == "<nil>" {
			return nil, &JobError{Msg: "Ledger name is required.", Retryable: false}
		}
		parent, _ := payload["parent_group"].(string)
		res, err := a.createLedger(company, name, parent)
		if err != nil {
			return wrap(nil, err)
		}
		return map[string]any{"ok": true, "ledger": name, "result": res}, nil
	case "tally.post_voucher":
		voucher, _ := payload["voucher"].(map[string]any)
		if voucher == nil {
			return nil, &JobError{Msg: "Job payload has no voucher object.", Retryable: false}
		}
		date := strings.ReplaceAll(fmt.Sprint(voucher["date"]), "-", "")
		if _, err := time.Parse("20060102", date); err != nil {
			return nil, &JobError{Msg: "Invalid voucher date."}
		}
		entries, err := normaliseEntries(voucher)
		if err != nil {
			return wrap(nil, err)
		}
		exact := map[string]string{}
		for _, m := range a.fetchMasters(company) {
			norm := strings.Join(strings.Fields(strings.ToLower(m)), " ")
			if _, ok := exact[norm]; !ok {
				exact[norm] = strings.TrimSpace(m)
			}
		}
		for i := range entries {
			norm := strings.Join(strings.Fields(strings.ToLower(entries[i].Ledger)), " ")
			if ex, ok := exact[norm]; ok {
				entries[i].Ledger = ex
			}
		}
		if payload["auto_create_masters"] == true {
			if len(exact) == 0 {
				return nil, &JobError{Msg: "TallyPrime was not reachable on the connector PC, so missing ledgers could not be checked or created; nothing was posted.", Retryable: true}
			}
			for _, e := range entries {
				norm := strings.Join(strings.Fields(strings.ToLower(e.Ledger)), " ")
				if _, ok := exact[norm]; !ok {
					if _, err := a.createLedger(company, e.Ledger, e.Parent); err != nil {
						return nil, &JobError{Msg: fmt.Sprintf("Ledger '%s' could not be created in Tally, so the voucher was not posted.", e.Ledger), Retryable: false}
					}
					exact[norm] = e.Ledger
				}
			}
		}
		reference, _ := voucher["reference"].(string)
		if reference == "" {
			reference = fmt.Sprint(envelope["idempotency_key"])
		}
		reference = truncate(reference, 100)
		isOptional := payload["is_optional"] != false
		res, err := a.postVoucher(company, voucher, entries, isOptional, reference)
		if err != nil {
			return wrap(nil, err)
		}
		return map[string]any{"ok": true, "company_id": company,
			"reference": reference, "is_optional": isOptional,
			"message": res["message"]}, nil
	default:
		return nil, &JobError{Msg: "Unsupported job type: " + jobType, Retryable: false}
	}
}

// ---------- autostart (Windows) ----------
func installAutostart() {
	if runtime.GOOS != "windows" {
		return
	}
	exe, err := os.Executable()
	if err != nil {
		return
	}
	// Copy self to a stable per-user location so autostart survives
	// the Downloads folder being cleaned.
	home, _ := os.UserHomeDir()
	destDir := filepath.Join(home, ".bridge-ai")
	_ = os.MkdirAll(destDir, 0o700)
	dest := filepath.Join(destDir, "TallyBridgeConnector.exe")
	if !strings.EqualFold(exe, dest) {
		if data, err := os.ReadFile(exe); err == nil {
			_ = os.WriteFile(dest, data, 0o755)
		} else {
			dest = exe
		}
	}
	cmd := exec.Command("reg", "add",
		`HKCU\Software\Microsoft\Windows\CurrentVersion\Run`,
		"/v", "TallyBridgeConnector", "/t", "REG_SZ",
		"/d", `"`+dest+`"`, "/f")
	_ = cmd.Run()
	fmt.Println("Auto-start installed: the connector will run when you sign in to Windows.")
}

// ---------- main ----------
func main() {
	server := os.Getenv("BRIDGE_SERVER_URL")
	if server == "" {
		server = defaultServer
	}
	tallyURL := os.Getenv("BRIDGE_TALLY_URL")
	if tallyURL == "" {
		tallyURL = "http://localhost:9000"
	}
	args := os.Args[1:]
	command := ""
	code := os.Getenv("BRIDGE_PAIRING_CODE")
	name := ""
	for i := 0; i < len(args); i++ {
		switch args[i] {
		case "--server":
			i++
			if i < len(args) {
				server = args[i]
			}
		case "--tally-url":
			i++
			if i < len(args) {
				tallyURL = args[i]
			}
		case "--code":
			i++
			if i < len(args) {
				code = args[i]
			}
		case "--name":
			i++
			if i < len(args) {
				name = args[i]
			}
		case "--once":
			command = "once"
		default:
			if !strings.HasPrefix(args[i], "-") && command == "" {
				command = args[i]
			}
		}
	}
	parsed, err := url.Parse(server)
	if err != nil || parsed.Hostname() == "" ||
		(parsed.Scheme == "http" && parsed.Hostname() != "localhost" &&
			parsed.Hostname() != "127.0.0.1") {
		fmt.Fprintln(os.Stderr, "Server must be an https URL.")
		os.Exit(2)
	}
	agent := &Agent{
		Server:   strings.TrimRight(server, "/"),
		TallyURL: tallyURL,
		Path:     statePath(),
		Client:   &http.Client{Timeout: 20 * time.Second},
	}
	agent.State = loadState(agent.Path)
	if s, _ := agent.State["server_url"].(string); s != "" && os.Getenv("BRIDGE_SERVER_URL") == "" && command == "" {
		agent.Server = s
	}

	fmt.Println("TallyBridge Connector")
	fmt.Println("Server:", agent.Server)
	fmt.Println("Tally: ", agent.TallyURL)

	if command == "status" {
		fmt.Printf("Paired: %v\nCompanies: %v\n", agent.paired(),
			agent.State["allowed_companies"])
		return
	}

	if !agent.paired() || command == "pair" {
		if code == "" {
			fmt.Print("\nEnter the pairing code from TallyBridge (Account > Connect Tally): ")
			reader := bufio.NewReader(os.Stdin)
			line, _ := reader.ReadString('\n')
			code = strings.TrimSpace(line)
		}
		if name == "" {
			hostname, _ := os.Hostname()
			name = hostname
		}
		if err := agent.pair(code, name); err != nil {
			fmt.Fprintln(os.Stderr, "Pairing failed:", err)
			fmt.Fprintln(os.Stderr, "Codes expire in 15 minutes — generate a fresh one and retry.")
			pauseIfWindows()
			os.Exit(1)
		}
		fmt.Println("Paired successfully. Companies:", agent.State["allowed_companies"])
		installAutostart()
		if command == "pair" {
			return
		}
	}

	if command == "once" {
		out, err := agent.runOnce()
		fmt.Println(out)
		if err != nil {
			fmt.Fprintln(os.Stderr, "Error:", err)
			os.Exit(1)
		}
		return
	}

	fmt.Println("Connector running — keep TallyPrime open with your company. Press Ctrl+C to stop.")
	failures := 0
	for {
		out, err := agent.runOnce()
		if err != nil {
			failures++
			delay := time.Duration(1<<min(failures, 8)) * time.Second
			if delay > 300*time.Second {
				delay = 300 * time.Second
			}
			fmt.Println(time.Now().Format("15:04:05"), "waiting:", err)
			time.Sleep(delay)
			continue
		}
		failures = 0
		if !strings.HasPrefix(out, "idle") {
			fmt.Println(time.Now().Format("15:04:05"), out)
			continue
		}
		time.Sleep(5 * time.Second)
	}
}

func min(a, b int) int {
	if a < b {
		return a
	}
	return b
}

func pauseIfWindows() {
	if runtime.GOOS == "windows" {
		fmt.Print("Press Enter to close...")
		_, _ = bufio.NewReader(os.Stdin).ReadString('\n')
	}
}
