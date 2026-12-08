import TRLaw.Kernel

/-!
# TRLaw bill kernel

Hand-written core for linting a bill: what it does to the structure of the
acts it amends, and what references look up before and after it.

The step-1 kernel (`TRLaw.Act`) knows which articles of an act exist and
whether they are in force. A bill also works inside articles: it adds fıkras
after the second one (the later ones move down: *teselsül*), rewrites a
fıkra, adds bents, repeals a bent. So here an article carries its fıkras in
order, each with its bents in order, and every place is a **position**
(1-based), as Turkish numbering is: the third fıkra is whatever is third
after the bill. Bent letters are turned into positions by the Python
generator, which knows each fıkra's letter scheme (old acts skip ç, ğ, ı …).

* `World`: the acts a bill touches or its references look into, each a list
  of articles. An article lists its fıkras only where they matter
  (`fikras = none` otherwise), so a claim about the inside of an article whose
  structure was not encoded fails to check instead of passing silently.
* `Op`: the structural steps of a bill, in order; `applyAll` runs them.
* `Claim`: a place and the verdict looking it up gives; `check` recomputes
  the verdicts, and `check_sound` says what a successful check means.
* `Moved`: the fıkra now at a position came from another one (0: the bill
  added it). A reference that kept its number but now points at a different
  fıkra is the quiet kind of breakage a renumbering causes.

Each generated bill module proves, by kernel evaluation, that the claims
about the acts before the bill hold of the encoded pre-state, and that the
claims after the bill hold of `applyAll pre ops`.
-/

namespace TRLaw.Bill
open TRLaw

structure Fk where
  orig  : Nat            -- its position before the bill; 0 if the bill adds it
  st    : Verdict
  bents : List Verdict
  deriving Repr

structure Art where
  code   : Code
  st     : Verdict
  fikras : Option (List Fk)  -- none: structure not encoded
  deriving Repr

abbrev ActS := List Art
abbrev World := List ActS

/-- A fıkra the bill adds, with `n` bents. -/
def newFk (n : Nat) : Fk := ⟨0, .resolves, List.replicate n .resolves⟩

/-! ## List helpers (structural, so the kernel evaluates them) -/

def nth? {α} : List α → Nat → Option α
  | [], _ => none
  | x :: _, 0 => some x
  | _ :: xs, n + 1 => nth? xs n

def modifyNth {α} (f : α → α) : Nat → List α → List α
  | _, [] => []
  | 0, x :: xs => f x :: xs
  | n + 1, x :: xs => x :: modifyNth f n xs

/-- Insert `ys` before position `n` (0-based); past the end, append. -/
def insertNth {α} (ys : List α) : Nat → List α → List α
  | 0, xs => ys ++ xs
  | _, [] => ys
  | n + 1, x :: xs => x :: insertNth ys n xs

def findArt (c : Code) : ActS → Option Art
  | [] => none
  | a :: as => if Nat.beq a.code c then some a else findArt c as

def modArt (c : Code) (f : Art → Art) : ActS → ActS
  | [] => []
  | a :: as => if Nat.beq a.code c then f a :: as else a :: modArt c f as

/-- Put an article in place: replace the one with its code, or append. -/
def putArt (a' : Art) (s : ActS) : ActS :=
  match findArt a'.code s with
  | some _ => modArt a'.code (fun _ => a') s
  | none => s ++ [a']

def modFks (f : List Fk → List Fk) (a : Art) : Art :=
  { a with fikras := a.fikras.map f }

/-! ## Operations -/

/-- One structural step. `act` indexes the `World`; fıkra and bent positions
are 1-based except the insertion points `pos`, which count the places before. -/
inductive Op where
  | setArt       (act : Nat) (c : Code) (bents : List Nat)  -- add or rewrite an article: its fıkras' bent counts
  | repealArt    (act : Nat) (c : Code)
  | addFikras    (act : Nat) (c : Code) (pos : Nat) (bents : List Nat)
  | replaceFikra (act : Nat) (c : Code) (fk : Nat) (bents : Nat)
  | repealFikra  (act : Nat) (c : Code) (fk : Nat)
  | addBents     (act : Nat) (c : Code) (fk : Nat) (pos : Nat) (n : Nat)
  | repealBent   (act : Nat) (c : Code) (fk : Nat) (b : Nat)
  deriving Repr

def inFk (c : Code) (k : Nat) (f : Fk → Fk) : ActS → ActS :=
  modArt c (modFks (modifyNth f (k - 1)))

def Op.apply : Op → World → World
  | .setArt i c bs, w => modifyNth (putArt ⟨c, .resolves, some (bs.map newFk)⟩) i w
  | .repealArt i c, w => modifyNth (modArt c fun a => { a with st := .repealed }) i w
  | .addFikras i c p bs, w => modifyNth (modArt c (modFks (insertNth (bs.map newFk) p))) i w
  | .replaceFikra i c k n, w =>
      modifyNth (inFk c k fun f => { f with st := .resolves, bents := List.replicate n .resolves }) i w
  | .repealFikra i c k, w => modifyNth (inFk c k fun f => { f with st := .repealed }) i w
  | .addBents i c k p n, w =>
      modifyNth (inFk c k fun f => { f with bents := insertNth (List.replicate n .resolves) p f.bents }) i w
  | .repealBent i c k b, w =>
      modifyNth (inFk c k fun f => { f with bents := modifyNth (fun _ => .repealed) (b - 1) f.bents }) i w

def applyAll (w : World) : List Op → World
  | [] => w
  | o :: os => applyAll (o.apply w) os

/-! ## Looking places up -/

/-- `fk = 0`: the article itself; `b = 0`: the fıkra itself. A repealed
article or fıkra answers for everything inside it. -/
def Art.lookup (a : Art) (fk b : Nat) : Option Verdict :=
  if fk == 0 then some a.st
  else if !(a.st.beq .resolves) then some a.st
  else match a.fikras with
    | none => none
    | some fs => match nth? fs (fk - 1) with
      | none => some .missing
      | some f =>
        if b == 0 then some f.st
        else if !(f.st.beq .resolves) then some f.st
        else some ((nth? f.bents (b - 1)).getD .missing)

/-- An act lists every article code it has, so an absent code is missing. -/
def World.lookup (w : World) (i : Nat) (c : Code) (fk b : Nat) : Option Verdict :=
  match nth? w i with
  | none => none
  | some s => match findArt c s with
    | none => some .missing
    | some a => a.lookup fk b

def World.origin (w : World) (i : Nat) (c : Code) (fk : Nat) : Option Nat :=
  match nth? w i with
  | none => none
  | some s => match findArt c s with
    | none => none
    | some a => match a.fikras with
      | none => none
      | some fs => (nth? fs (fk - 1)).map (·.orig)

/-! ## Claims -/

structure Claim where
  act     : Nat
  code    : Code
  fk      : Nat := 0
  bent    : Nat := 0
  verdict : Verdict

structure Moved where
  act  : Nat
  code : Code
  fk   : Nat
  orig : Nat

def check (w : World) : List Claim → Bool
  | [] => true
  | c :: cs =>
    (match w.lookup c.act c.code c.fk c.bent with
     | some v => v.beq c.verdict
     | none => false) && check w cs

def checkMoved (w : World) : List Moved → Bool
  | [] => true
  | m :: ms =>
    (match w.origin m.act m.code m.fk with
     | some o => Nat.beq o m.orig
     | none => false) && checkMoved w ms

theorem Verdict.beq_eq : ∀ {a b : Verdict}, a.beq b = true → a = b := by
  intro a b h; cases a <;> cases b <;> first | rfl | (simp [Verdict.beq] at h)

/-- A claim list that checks gives each claim its stated verdict. -/
theorem check_sound (w : World) :
    ∀ (cs : List Claim), check w cs = true →
      ∀ c ∈ cs, w.lookup c.act c.code c.fk c.bent = some c.verdict := by
  intro cs
  induction cs with
  | nil => intro _ c h; cases h
  | cons x xs ih =>
    intro h c hc
    simp only [check, Bool.and_eq_true] at h
    rcases List.mem_cons.mp hc with rfl | hc
    · have h1 := h.1
      revert h1
      cases w.lookup c.act c.code c.fk c.bent with
      | none => simp
      | some v => intro h1; simp only at h1; rw [Verdict.beq_eq h1]
    · exact ih h.2 c hc

theorem checkMoved_sound (w : World) :
    ∀ (ms : List Moved), checkMoved w ms = true →
      ∀ m ∈ ms, w.origin m.act m.code m.fk = some m.orig := by
  intro ms
  induction ms with
  | nil => intro _ m h; cases h
  | cons x xs ih =>
    intro h m hm
    simp only [checkMoved, Bool.and_eq_true] at h
    rcases List.mem_cons.mp hm with rfl | hm
    · have h1 := h.1
      revert h1
      cases w.origin m.act m.code m.fk with
      | none => simp
      | some o => intro h1; simp only at h1; rw [Nat.eq_of_beq_eq_true h1]
    · exact ih h.2 m hm

/-- Applying no operations leaves the world as it is. -/
@[simp] theorem applyAll_nil (w : World) : applyAll w [] = w := rfl

theorem applyAll_append (w : World) (xs ys : List Op) :
    applyAll w (xs ++ ys) = applyAll (applyAll w xs) ys := by
  induction xs generalizing w with
  | nil => rfl
  | cons x xs ih => exact ih (x.apply w)

/-- A step on one act leaves every other act as it was. -/
theorem nth_modifyNth_ne {α} (f : α → α) :
    ∀ (i j : Nat) (xs : List α), i ≠ j → nth? (modifyNth f i xs) j = nth? xs j := by
  intro i j xs
  induction xs generalizing i j with
  | nil => intro _; cases i <;> rfl
  | cons x xs ih =>
    intro h
    cases i with
    | zero => cases j with
      | zero => exact absurd rfl h
      | succ j => rfl
    | succ i => cases j with
      | zero => rfl
      | succ j => exact ih i j (fun e => h (congrArg _ e))

def Op.act : Op → Nat
  | .setArt i .. | .repealArt i .. | .addFikras i .. | .replaceFikra i .. | .repealFikra i ..
  | .addBents i .. | .repealBent i .. => i

theorem Op.frame (o : Op) (w : World) (j : Nat) (h : o.act ≠ j) :
    nth? (o.apply w) j = nth? w j := by
  cases o <;> exact nth_modifyNth_ne _ _ _ _ h

/-- The faults: claims whose verdict is not `resolves`. -/
def faults (cs : List Claim) : List Claim :=
  cs.filter (fun c => !(c.verdict.beq .resolves))

end TRLaw.Bill
