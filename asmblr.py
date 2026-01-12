import sys
import os

# -------------------------
# ISA DEFINITIONS
# -------------------------

REGS = {
    "regA": 0,
    "regB": 1,
    "regC": 2,
    "regD": 3,
    "regE": 4,
    "regF": 5,
    "XR":   6,
}

# 4-bit opcodes (0x0 - 0xF)
OPCODES = {
    "datc": 0x1,

    "add":  0x2,
    "sub":  0x3,
    "cmp":  0x4,
    "inc":  0x5,
    "dec":  0x6,

    "out":  0x7,
    "in":   0x8,

    "jmp":  0x9,
    "jz":   0xA,
    "jnz":  0xB,
    "hlt":  0xF,
}


# -------------------------
# HELPERS
# -------------------------

def encode32(op, mode, rs, rd, imm):
    """
    Encode 32-bit instruction with 4-bit opcode and 16-bit immediate:
    [opcode 4][mode 4][src 4][dst 4][imm 16]
    
    High word (bits 31-16): [opcode 4][mode 4][src 4][dst 4]
    Low word (bits 15-0):   [immediate 16]
    """
    high = ((op & 0xF) << 12) | ((mode & 0xF) << 8) | ((rs & 0xF) << 4) | (rd & 0xF)
    low  = imm & 0xFFFF
    return high, low

def load_glyphs(path="glyph_map.txt"):
    glyphs = {}
    try:
        with open(path, "r") as f:
            for line in f:
                line = line.strip()
                if not line or "=" not in line:
                    continue
                name, val = line.split("=", 1)
                glyphs[name.strip()] = int(val.strip(), 0)
    except FileNotFoundError:
        pass  # glyphs optional
    return glyphs

GLYPHS = load_glyphs()


# -------------------------
# PASS 1 – COLLECT LABELS
# -------------------------

def collect_labels(lines, base_addr=0):
    """
    Collect labels and calculate their absolute addresses.
    Expands pseudo-instructions (like prnt) before counting.
    
    Args:
        lines: Source code lines
        base_addr: Base address where code will be loaded (default 0x0000)
    
    Returns:
        Dictionary mapping label names to absolute addresses
    """
    labels = {}
    pc = 0

    for lineno, line in enumerate(lines, 1):
        line = line.split("//")[0].strip()
        if not line:
            continue

        if line.endswith(":"):
            label = line[:-1]
            if label in labels:
                raise ValueError(f"Line {lineno}: duplicate label '{label}'")
            labels[label] = base_addr + (pc * 2)
        else:
            # Check if it's a pseudo-instruction that expands
            parts = line.replace(",", "").split()
            inst = parts[0].lower()
            
            if inst == "prnt":
                # prnt expands to: (datc + out) * string_length
                if len(parts) < 2:
                    raise ValueError(f"Line {lineno}: PRNT expects a string")
                string = ' '.join(parts[1:]).strip('"')
                pc += len(string) * 2  # 2 instructions per character
            else:
                pc += 1

    return labels

# -------------------------
# PASS 2 – ASSEMBLE
# -------------------------

def assemble(lines, labels):
    program = []

    def resolve(token, lineno):
        # label
        if token in labels:
            val = labels[token]
            if val > 0xFFFF:
                raise ValueError(
                    f"Line {lineno}: label '{token}' address {val} (0x{val:X}) "
                    f"exceeds 16-bit range (max 65535)"
                )
            return val

        # glyph symbolic constant
        if token in GLYPHS:
            val = GLYPHS[token]
            if val > 0xFFFF:
                raise ValueError(
                    f"Line {lineno}: glyph '{token}' value {val} (0x{val:X}) "
                    f"exceeds 16-bit range (max 65535)"
                )
            return val

        # numeric literal
        try:
            val = int(token, 0)
            if val < 0 or val > 0xFFFF:
                raise ValueError(
                    f"Line {lineno}: immediate {val} (0x{val:X}) "
                    f"out of 16-bit range (0-65535)"
                )
            return val
        except ValueError:
            raise ValueError(
                f"Line {lineno}: unknown symbol '{token}' "
                "(not a label, glyph, or number)"
            )


    for lineno, line in enumerate(lines, 1):
        line = line.split("//")[0].strip()
        if not line or line.endswith(":"):
            continue

        parts = line.replace(",", "").split()
        inst = parts[0].lower()

        # -------- PSEUDO-INSTRUCTIONS --------
        if inst == "prnt":
            # prnt "HELLO" expands to multiple datc + out instructions
            if len(parts) < 2:
                raise ValueError(f"Line {lineno}: PRNT expects a string")
            
            # Join all parts after prnt and remove quotes
            string = ' '.join(parts[1:]).strip('"').strip("'")
            
            if not string:
                raise ValueError(f"Line {lineno}: PRNT string cannot be empty")
            
            # Expand to instructions for each character
            for char in string:
                # Get character code (use glyph if available, else ASCII)
                if char in GLYPHS:
                    char_code = GLYPHS[char]
                elif char == ' ':
                    char_code = GLYPHS.get('blank', ord(char))
                else:
                    char_code = ord(char)
                
                if char_code > 0xFFFF:
                    raise ValueError(f"Line {lineno}: Character '{char}' code {char_code} exceeds 16-bit range")
                
                # datc !regA <char_code>
                op = OPCODES["datc"]
                mode = 0b0001  # imm -> reg
                rd = REGS["regA"]
                rs = 0
                imm = char_code
                hi, lo = encode32(op, mode, rs, rd, imm)
                program.append(lo)
                program.append(hi)
                
                # out 0 regA (send to video char port)
                op = OPCODES["out"]
                mode = 0
                rs = REGS["regA"]
                rd = 0
                imm = 0  # Port 0 for video character
                hi, lo = encode32(op, mode, rs, rd, imm)
                program.append(lo)
                program.append(hi)
            
            continue  # Skip normal instruction processing

        if inst not in OPCODES:
            raise ValueError(f"Line {lineno}: unknown instruction '{inst}'")

        op = OPCODES[inst]
        mode = rd = rs = imm = 0

        # -------- DATC --------
        if inst == "datc":
            if len(parts) != 3:
                raise ValueError(f"Line {lineno}: DATC expects 2 operands")

            a, b = parts[1], parts[2]

            def is_dest(tok: str) -> bool:
                return tok.startswith("!")

            def undest(tok: str) -> str:
                return tok[1:] if tok.startswith("!") else tok

            # Preferred syntax: datc <src> !<dst>
            # Also allow:       datc !<dst> <src>
            if is_dest(a) or is_dest(b):
                if is_dest(a) and is_dest(b):
                    raise ValueError(f"Line {lineno}: DATC cannot have two destinations")

                if is_dest(a):
                    dst = undest(a)
                    src = b
                else:
                    dst = undest(b)
                    src = a

                if dst not in REGS:
                    raise ValueError(f"Line {lineno}: invalid DATC destination '{dst}'")

                # src is immediate / label / glyph => imm -> reg
                if not src.startswith(("$", "#")) and src not in REGS:
                    mode = 0b0001          # imm -> reg
                    rd = REGS[dst]
                    imm = resolve(src, lineno)

                # src is register => reg -> reg
                elif src in REGS:
                    mode = 0b0000          # reg -> reg
                    rd = REGS[dst]
                    rs = REGS[src]

                # src is #regX => [regX] -> reg
                elif src.startswith("#"):
                    areg = src[1:]
                    if areg not in REGS:
                        raise ValueError(f"Line {lineno}: invalid address register '{areg}'")
                    mode = 0b0100          # [reg] -> reg
                    rd = REGS[dst]
                    rs = REGS[areg]

                else:
                    raise ValueError(f"Line {lineno}: invalid DATC source '{src}'")

            else:
                # Legacy shorthand forms (no '!')
                # datc regA regB      => regB <- regA
                if a in REGS and b in REGS:
                    mode = 0b0000
                    rd, rs = REGS[b], REGS[a]

                # datc regA 0x2000    => [abs] <- regA
                elif a in REGS and not b.startswith(("$", "#")):
                    mode = 0b0011          # reg -> [abs]
                    rs = REGS[a]
                    imm = resolve(b, lineno)

                # datc 0x2000 regA    => regA <- [abs]
                elif b in REGS and not a.startswith(("$", "#")):
                    mode = 0b0010          # [abs] -> reg
                    rd = REGS[b]
                    imm = resolve(a, lineno)

                # datc regA $regB     => [regB] <- regA
                elif a in REGS and b.startswith("$"):
                    mode = 0b0101          # reg -> [reg]
                    rs = REGS[a]
                    addr_reg = b[1:]
                    if addr_reg not in REGS:
                        raise ValueError(f"Line {lineno}: invalid address register '{addr_reg}'")
                    rd = REGS[addr_reg]

                # datc #regB regA     => regA <- [regB]
                elif a.startswith("#") and b in REGS:
                    mode = 0b0100          # [reg] -> reg
                    addr_reg = a[1:]
                    if addr_reg not in REGS:
                        raise ValueError(f"Line {lineno}: invalid address register '{addr_reg}'")
                    rs = REGS[addr_reg]
                    rd = REGS[b]

                else:
                    raise ValueError(f"Line {lineno}: invalid DATC operands '{a} {b}'")

        # -------- ALU --------
        elif inst in ("add", "sub", "cmp"):
            rd = REGS[parts[1]]
            rs = REGS[parts[2]]

        elif inst in ("inc", "dec"):
            rd = REGS[parts[1]]

        # -------- I/O --------
        elif inst == "out":
            # Syntax: out <port> <reg>
            # Example: out 1 regA
            if len(parts) != 3:
                raise ValueError(f"Line {lineno}: OUT expects port and register")
            
            port_token = parts[1]
            reg_token = parts[2]
            
            if reg_token not in REGS:
                raise ValueError(f"Line {lineno}: OUT requires a register, got '{reg_token}'")
            
            imm = resolve(port_token, lineno)  # Port number
            rs = REGS[reg_token]                # Register with data

        elif inst == "in":
            # Syntax: in <port> <reg>
            # Example: in 2 regB
            if len(parts) != 3:
                raise ValueError(f"Line {lineno}: IN expects port and register")
            
            port_token = parts[1]
            reg_token = parts[2]
            
            if reg_token not in REGS:
                raise ValueError(f"Line {lineno}: IN requires a register, got '{reg_token}'")
            
            imm = resolve(port_token, lineno)  # Port number
            rd = REGS[reg_token]                # Destination register

        # -------- FLOW --------
        elif inst in ("jmp", "jz", "jnz"):
            imm = resolve(parts[1], lineno)

        elif inst == "hlt":
            pass

        hi, lo = encode32(op, mode, rs, rd, imm)
        program.append(lo)
        program.append(hi)


    if not program:
        raise RuntimeError("Assembler produced 0 instructions")

    return program

# -------------------------
# OUTPUT
# -------------------------

def write_v2_raw(words, outpath):
    with open(outpath, "w") as f:
        f.write("v2.0 raw\n")
        for w in words:
            f.write(f"{w:04X}\n")


# -------------------------
# MAIN
# -------------------------

if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description='TC163 Assembler for NIKO162')
    parser.add_argument('source', help='Source file (.tcal16)')
    parser.add_argument('--base', type=str, default='0x0000',
                      help='Base address where code will be loaded (default: 0x0000)')
    parser.add_argument('-o', '--output', help='Output file (default: source.tcb16)')
    
    args = parser.parse_args()
    
    # Parse base address
    try:
        base_addr = int(args.base, 0)
        if base_addr < 0 or base_addr > 0xFFFF:
            print(f"Error: Base address must be 0x0000-0xFFFF, got {args.base}")
            sys.exit(1)
    except ValueError:
        print(f"Error: Invalid base address '{args.base}'")
        sys.exit(1)
    
    src = args.source
    out = args.output if args.output else os.path.splitext(src)[0] + ".tcb16"

    try:
        with open(src) as f:
            lines = f.readlines()

        labels = collect_labels(lines, base_addr)
        program = assemble(lines, labels)
        write_v2_raw(program, out)

        print(f"✓ Assembled {len(program)//2} instructions → {out}")
        print(f"  Base address: 0x{base_addr:04X}")
        print(f"  Code range: 0x{base_addr:04X}-0x{base_addr + len(program) - 1:04X}")
        print(f"  Instruction format: [opcode 4][mode 4][src 4][dst 4][imm 16]")
        
        if labels:
            print(f"\n  Labels defined:")
            for label, addr in sorted(labels.items(), key=lambda x: x[1]):
                print(f"    {label:20s} = 0x{addr:04X}")
                
    except Exception as e:
        print(f"Error: {e}")
        sys.exit(1)